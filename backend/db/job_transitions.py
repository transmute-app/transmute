"""Shared SQLite transitions for conversion and compression queues."""
import sqlite3
import uuid
from typing import Optional

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
TERMINAL_STATUSES = {STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED}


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
        with self.conn:
            cursor = self.conn.execute(
                f"UPDATE {self.TABLE_NAME} SET "  # nosec B608
                "status = ?, attempt_id = NULL, completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND user_id = ? AND status IN (?, ?) AND output_file_id IS NULL",
                (STATUS_CANCELLED, job_id, user_id, STATUS_QUEUED, STATUS_RUNNING),
            )
            return cursor.rowcount == 1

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

    def fail_running_jobs(self, error_message: str) -> int:
        """Mark every currently running job as failed.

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
