"""Shared SQLite transitions for conversion and compression queues."""
import json
import logging
import sqlite3
import stat
import uuid
from contextlib import closing
from pathlib import Path
from typing import Optional

from core import compute_sha256_checksum, media_type_extensions
from .compression_db import CompressionDB
from .conversion_db import ConversionDB
from .file_db import FileDB
from .settings_db import SettingsDB

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
TERMINAL_STATUSES = {STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED}


def _managed_path(path: Path, directory: Path, file_id: str) -> bool:
    return (
        path.name.partition(".")[0] == file_id
        and path.parent.resolve() == directory.resolve()
        and not path.is_symlink()
    )


def _remove_untracked_output(
    directory: Path, output_id: str, media_type: str, compress: bool, *, filename: str | None = None,
) -> None:
    # A reservation survives a crash between rename and metadata insertion.
    # Only the exact UUID filename (or a multi-file conversion ZIP) is ours.
    try:
        if str(uuid.UUID(output_id)) != output_id:
            return
    except ValueError:
        return
    extensions = {media_type_extensions.get(media_type, media_type)}
    if not compress:
        extensions.add("zip")
    for extension in extensions:
        if not extension or not all(c.isalnum() or c in "._-" for c in extension):
            continue
        path = directory / f"{output_id}.{extension}"
        if filename is not None and path.name != filename:
            continue
        try:
            if not path.is_symlink() and path.is_file():
                path.unlink(missing_ok=True)
        except OSError:
            logging.getLogger(__name__).warning("Could not remove output %s", path, exc_info=True)


def _recover_output_file(row: sqlite3.Row, directory: Path, compress: bool) -> bool:
    """Only a verified output can replace the original after an interruption."""
    output_id = row["output_file_id"]
    if not row["published"]:
        _remove_untracked_output(directory, output_id, row["media"], compress)
        return False
    if not row["storage_path"] or not row["sha256_checksum"]:
        return False
    path = Path(row["storage_path"])
    try:
        if not _managed_path(path, directory, output_id):
            return False
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            return False
        if info.st_size == row["size_bytes"] and compute_sha256_checksum(path) == row["sha256_checksum"]:
            return True
        # Keep potentially salvageable bytes if the original is already gone.
        if row["source_path"] and Path(row["source_path"]).is_file():
            _remove_untracked_output(directory, output_id, row["media"], compress, filename=path.name)
    except FileNotFoundError:
        return False
    except OSError:
        logging.getLogger(__name__).warning("Could not verify output %s", output_id, exc_info=True)
    return False


class JobTransitions:
    """Both job tables use validated table names and the same lifecycle."""

    def claim_next_queued_job(self) -> Optional[dict]:
        """Atomically pick the oldest queued job and mark it running.

        Capture the new attempt ID before releasing the lock. A cancellation
        and retry can claim the same job ID immediately after commit.
        """
        # BEGIN IMMEDIATE acquires the reserved lock so two workers cannot
        # both observe the same queued job and double-claim it.
        try:
            self.conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            return None
        try:
            cursor = self.conn.cursor()
            cursor.row_factory = sqlite3.Row
            cursor.execute(
                f"SELECT * FROM {self.TABLE_NAME} WHERE status = ? "  # nosec B608
                f"ORDER BY created_at ASC, rowid ASC LIMIT 1",
                (STATUS_QUEUED,),
            )
            row = cursor.fetchone()
            if row is None:
                self.conn.commit()
                return None
            job_id = row["id"]
            self.conn.execute(
                f"UPDATE {self.TABLE_NAME} "  # nosec B608
                f"SET status = ?, attempt_id = ?, started_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                f"WHERE id = ?",
                (STATUS_RUNNING, str(uuid.uuid4()), job_id),
            )
            job = self.get_job(job_id)
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

        return job

    def reserve_output(self, job_id: str, attempt_id: str, output_file_id: str) -> bool:
        """Block cancellation before publishing files or deleting originals."""
        with self.conn:
            cursor = self.conn.execute(
                f"UPDATE {self.TABLE_NAME} SET output_file_id = ? "  # nosec B608
                "WHERE id = ? AND status = ? AND attempt_id = ? AND output_file_id IS NULL",
                (output_file_id, job_id, STATUS_RUNNING, attempt_id),
            )
            return cursor.rowcount == 1

    def mark_completed(self, job_id: str, output_file_id: str, *, attempt_id: str | None = None) -> None:
        with self.conn:
            self.conn.execute(
                f"UPDATE {self.TABLE_NAME} SET "  # nosec B608
                "status = ?, output_file_id = ?, error_message = NULL, attempt_id = NULL, "
                "completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND status IN (?, ?) AND (? IS NULL OR attempt_id = ?)",
                (STATUS_COMPLETED, output_file_id, job_id, STATUS_QUEUED, STATUS_RUNNING, attempt_id, attempt_id),
            )

    def mark_failed(self, job_id: str, error_message: str, *, attempt_id: str | None = None) -> None:
        with self.conn:
            self.conn.execute(
                f"UPDATE {self.TABLE_NAME} SET "  # nosec B608
                "status = ?, error_message = ?, output_file_id = NULL, attempt_id = NULL, "
                "completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND status IN (?, ?) AND (? IS NULL OR attempt_id = ?)",
                (STATUS_FAILED, error_message, job_id, STATUS_QUEUED, STATUS_RUNNING, attempt_id, attempt_id),
            )

    def cancel_job(self, job_id: str, user_id: str) -> bool:
        """Invalidate the current attempt, including when immediately retried."""
        return bool(self.cancel_jobs([job_id], user_id))

    def cancel_jobs(self, job_ids: list[str], user_id: str) -> list[str]:
        """Cancel only owned jobs that have not started publishing their output."""
        # Bind the selection once, even if it exceeds SQLite's variable limit.
        with self.conn as conn:
            cursor = conn.execute(
                f"UPDATE {self.TABLE_NAME} SET "  # nosec B608
                "status = ?, attempt_id = NULL, completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                "WHERE id IN (SELECT value FROM json_each(?)) AND user_id = ? "
                "AND status IN (?, ?) AND output_file_id IS NULL RETURNING id",
                (STATUS_CANCELLED, json.dumps(job_ids), user_id, STATUS_QUEUED, STATUS_RUNNING),
            )
            return [row[0] for row in cursor]

    def retry_terminal_job(self, job_id: str, user_id: str) -> bool:
        """Re-queue a job that previously ended in failed or cancelled.

        Resets progress/error/timestamps/output so the worker treats it as a
        fresh queued job. Returns True when a row was updated, False otherwise.
        """
        with self.conn:
            cursor = self.conn.execute(
                f"UPDATE {self.TABLE_NAME} SET "  # nosec B608
                f"status = ?, progress = 0, error_message = NULL, "
                f"output_file_id = NULL, started_at = NULL, completed_at = NULL, "
                f"updated_at = CURRENT_TIMESTAMP "
                f"WHERE id = ? AND user_id = ? AND status IN (?, ?)",
                (STATUS_QUEUED, job_id, user_id, STATUS_FAILED, STATUS_CANCELLED),
            )
            return cursor.rowcount > 0

    def update_progress(self, job_id: str, progress: int) -> None:
        progress = max(0, min(100, int(progress)))
        with self.conn:
            self.conn.execute(
                f"UPDATE {self.TABLE_NAME} SET "  # nosec B608
                f"progress = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (progress, job_id),
            )

    def recover_published_jobs(self, outputs: ConversionDB | CompressionDB, relations) -> None:
        """Reconcile reserved files, history and source retention before failing interrupted jobs."""
        compress = isinstance(outputs, CompressionDB)
        key = "compressed_file_id" if compress else "converted_file_id"
        media = "COALESCE(j.source_media_type, f.media_type)" if compress else "j.output_format"
        other_outputs = ConversionDB if compress else CompressionDB
        with (
            closing(FileDB()) as files,
            closing(SettingsDB()) as preferences,
            closing(other_outputs()) as other,
            self.conn as conn,
        ):
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.cursor()
            cursor.row_factory = sqlite3.Row
            # Both queues share the output directory. Never reclaim a file owned
            # by the other queue or a different user.
            reserved = cursor.execute(f"""
                SELECT j.id, j.user_id, j.output_file_id, j.source_file_id, {media} AS media,
                       o.id AS published, o.storage_path, o.size_bytes, o.sha256_checksum,
                       f.storage_path AS source_path, s.keep_originals
                FROM {self.TABLE_NAME} j
                LEFT JOIN {outputs.TABLE_NAME} o ON o.id = j.output_file_id
                LEFT JOIN {files.TABLE_NAME} f ON f.id = j.source_file_id AND f.user_id = j.user_id
                LEFT JOIN {preferences.TABLE_NAME} s ON s.user_id = j.user_id
                WHERE j.status = ? AND j.output_file_id IS NOT NULL
                  AND (o.id IS NULL OR o.user_id = j.user_id)
                  AND NOT EXISTS (SELECT 1 FROM {other.TABLE_NAME} WHERE id = j.output_file_id)
            """, (STATUS_RUNNING,)).fetchall()  # nosec B608
            for row in reserved:
                job_id, output_id = row["id"], row["output_file_id"]
                if not _recover_output_file(row, self.settings.output_dir, compress):
                    # Clear History and TTL cleanup also enumerate metadata directly.
                    # Never pass a rejected storage path to their deletion helpers.
                    conn.execute(f"""
                        DELETE FROM {relations.TABLE_NAME} WHERE {key} = ? AND user_id = ?
                    """, (output_id, row["user_id"]))  # nosec B608
                    conn.execute(f"""
                        DELETE FROM {outputs.TABLE_NAME} WHERE id = ? AND user_id = ?
                    """, (output_id, row["user_id"]))  # nosec B608
                    # A second restart before fail_running_jobs must not treat
                    # an unreadable or sole remaining file as an unpublished rename.
                    conn.execute(f"""
                        UPDATE {self.TABLE_NAME} SET output_file_id = NULL WHERE id = ?
                    """, (job_id,))  # nosec B608
                    continue
                # History uses the relation. The server may have died between the
                # metadata and relation writes, or after deleting the source.
                conn.execute(f"""
                    INSERT INTO {relations.TABLE_NAME}
                        (original_file_id, {key}, original_filename, original_media_type,
                         original_extension, original_size_bytes, user_id)
                    SELECT source_file_id, output_file_id, source_filename, source_media_type,
                           source_extension, source_size_bytes, user_id
                    FROM {self.TABLE_NAME} j WHERE j.id = ? AND NOT EXISTS (
                        SELECT 1 FROM {relations.TABLE_NAME} r
                        WHERE r.{key} = j.output_file_id AND r.user_id = j.user_id
                    )
                """, (job_id,))  # nosec B608
                # Unlink first so a second interruption can safely retry the DB cleanup.
                if row["keep_originals"] == 0 and row["source_path"]:
                    source = Path(row["source_path"])
                    if _managed_path(source, self.settings.upload_dir, row["source_file_id"]):
                        source.unlink(missing_ok=True)
                        conn.execute(f"""
                            DELETE FROM {files.TABLE_NAME} WHERE id = ? AND user_id = ?
                        """, (row["source_file_id"], row["user_id"]))  # nosec B608
                conn.execute(f"""
                    UPDATE {self.TABLE_NAME} SET status = ?, attempt_id = NULL, error_message = NULL,
                        completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?
                """, (STATUS_COMPLETED, job_id))  # nosec B608

    def fail_running_jobs(self, error_message: str) -> int:
        """Mark remaining interrupted jobs as failed after reconciling published outputs.

        Used at startup to recover from crashes/restarts where the worker
        was interrupted mid-job. Returns the number of rows updated.
        """
        with self.conn:
            cursor = self.conn.execute(
                f"UPDATE {self.TABLE_NAME} SET "  # nosec B608
                f"status = ?, error_message = ?, attempt_id = NULL, output_file_id = NULL, "
                f"completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                f"WHERE status = ?",
                (STATUS_FAILED, error_message, STATUS_RUNNING),
            )
            return cursor.rowcount
