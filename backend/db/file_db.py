import sqlite3
import threading
from typing import Optional
from pathlib import Path
from core import get_settings, validate_sql_identifier, migrate_table_columns, assign_orphaned_rows_to_admin

'''
Anywhere you see # nosec B608, it is marking a Bandit false positive. The table 
name is validated and locked after initialization, and the values are 
parameterized to prevent SQL injection.
'''


# Sort keys accepted by FileDB.list_files, mapped to the ORDER BY expression.
# Only these fixed strings ever reach the SQL text; a caller-supplied key is
# looked up here and rejected if it is not a key. Text columns use NOCASE so the
# order matches the case-insensitive sort the Files table used in the browser.
FILE_SORT_COLUMNS = {
    "filename": "original_filename COLLATE NOCASE",
    "type": "media_type COLLATE NOCASE",
    "size": "size_bytes",
    "date": "created_at",
}


class FileDB:
    """Database class for managing file metadata.

    Handles storage and retrieval of metadata for uploaded files,
    including file identifiers, storage paths, media types, and checksums.

    Attributes:
        settings: Application settings instance.
        DB_PATH: Path to the SQLite database file.
        _TABLE_NAME: Name of the database table for file metadata.
        conn: Active SQLite database connection.
    """

    settings = get_settings()
    DB_PATH = settings.db_path
    _TABLE_NAME = settings.file_table_name

    @property
    def TABLE_NAME(self) -> str:
        """str: The validated, immutable table name."""
        return self._table_name

    def __init__(self) -> None:
        """Initialize FileDB, validate the table name, and create base tables."""
        # Validate and lock table name — immutable after init
        object.__setattr__(self, '_table_name', validate_sql_identifier(self._TABLE_NAME))
        self._local = threading.local()
        self._create_base_tables()

    @property
    def conn(self) -> sqlite3.Connection:
        """Return a thread-local SQLite connection, creating one if needed."""
        if not hasattr(self._local, 'conn') or self._local.conn is None:
            self._local.conn = sqlite3.connect(self.DB_PATH)
        return self._local.conn

    def _create_base_tables(self) -> None:
        """Create the base file metadata table and ensure required columns exist."""
        with self.conn:
            self.conn.execute(f"""
                CREATE TABLE IF NOT EXISTS {self.TABLE_NAME} (
                id TEXT PRIMARY KEY UNIQUE,
                storage_path TEXT,
                original_filename TEXT,
                media_type TEXT,
                extension TEXT,
                size_bytes INTEGER,
                sha256_checksum TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)  # nosec B608

        # Ensure every expected column exists (handles older DB schemas)
        migrate_table_columns(self.conn, self.TABLE_NAME, {
            "storage_path":     "TEXT",
            "original_filename": "TEXT",
            "media_type":       "TEXT",
            "extension":        "TEXT",
            "size_bytes":       "INTEGER",
            "sha256_checksum":  "TEXT",
            "created_at":       "TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
            "user_id":          "TEXT",
        })

        # Assign pre-auth orphaned rows to the first admin
        assign_orphaned_rows_to_admin(self.conn, self.TABLE_NAME)

    def create_tables(self) -> None:
        """Create the file metadata table if it does not already exist."""
        self._create_base_tables()

    def insert_file_metadata(self, metadata: dict) -> None:
        """Insert a new file metadata record into the database.

        Args:
            metadata: A dictionary containing the following required keys:
                id (str): Unique identifier for the file.
                storage_path (str): Path where the file is stored.
                original_filename (str): Original name of the uploaded file.
                media_type (str): MIME type of the file.
                extension (str): File extension.
                size_bytes (int): Size of the file in bytes.
                sha256_checksum (str): SHA-256 checksum of the file.

        Raises:
            ValueError: If the metadata dictionary contains missing or extra fields.
        """
        required_fields = [
            'id', 
            'storage_path',
            'original_filename',
            'media_type',
            'extension',
            'size_bytes',
            'sha256_checksum',
            'user_id'
        ]
        if metadata.keys() != set(required_fields):
            raise ValueError(f"Metadata must contain the following fields: {required_fields}. Missing or extra fields: {set(required_fields).symmetric_difference(metadata.keys())}")
        with self.conn:
            self.conn.execute(f"INSERT INTO {self.TABLE_NAME} (id, storage_path, original_filename, media_type, extension, size_bytes, sha256_checksum, user_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (  # nosec B608
                metadata['id'],
                metadata['storage_path'],
                metadata['original_filename'],
                metadata['media_type'],
                metadata['extension'],
                metadata['size_bytes'],
                metadata['sha256_checksum'],
                metadata['user_id'],
            ))  # nosec B608

    def _refresh_pdf_media_type(self, metadata: dict) -> dict:
        """Re-detect persisted PDF media types so stale subtype rows self-heal."""
        extension = (metadata.get('extension') or '').lower()
        media_type = (metadata.get('media_type') or '').lower()
        if extension != '.pdf' and not media_type.startswith('pdf'):
            return metadata

        storage_path = metadata.get('storage_path')
        if not storage_path:
            return metadata

        path = Path(storage_path)
        if not path.exists():
            return metadata

        try:
            from core.helper_functions import detect_media_type

            detected_media_type = detect_media_type(path)
        except Exception:
            return metadata

        if detected_media_type == media_type:
            return metadata

        with self.conn:
            self.conn.execute(
                f"UPDATE {self.TABLE_NAME} SET media_type = ? WHERE id = ?",  # nosec B608
                (detected_media_type, metadata['id']),
            )
        metadata['media_type'] = detected_media_type
        return metadata

    def get_file_metadata(self, file_id: str) -> Optional[dict]:
        """Retrieve metadata for a specific file by its ID.

        Args:
            file_id: The unique identifier of the file.

        Returns:
            A dictionary containing the file metadata, or None if no file
            with the given ID exists.
        """
        cursor = self.conn.cursor()
        cursor.row_factory = sqlite3.Row
        cursor.execute(f"SELECT * FROM {self.TABLE_NAME} WHERE id = ?", (file_id,))  # nosec B608
        row = cursor.fetchone()
        if row is None:
            return None
        return self._refresh_pdf_media_type(dict(row))

    @staticmethod
    def _file_filter(user_id: str | None, search: str) -> tuple[str, list]:
        clauses = []
        params = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(user_id)
        if search:
            clauses.append("instr(lower(original_filename), lower(?)) > 0")
            params.append(search)
        return (" WHERE " + " AND ".join(clauses) if clauses else ""), params

    def list_file_ids(self, user_id: str, search: str = "") -> list[str]:
        """Select across pages without inspecting files or computing conversion options."""
        where, params = self._file_filter(user_id, search)
        rows = self.conn.execute(
            f"SELECT id FROM {self.TABLE_NAME}{where} ORDER BY created_at DESC, rowid DESC",  # nosec B608
            params,
        )
        return [row[0] for row in rows]

    def list_files(
        self,
        user_id: str | None = None,
        *,
        search: str = "",
        sort_by: str | None = None,
        order: str = "desc",
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """Retrieve metadata for files, optionally filtered, sorted and paged.

        With no ``sort_by`` and no ``limit`` this behaves exactly as before: every
        matching row, in whatever order SQLite returns them.

        Args:
            user_id: Only return files owned by this user.
            search: Literal substring of the original filename.
            sort_by: One of ``FILE_SORT_COLUMNS`` (filename, type, size, date).
            order: ``"asc"`` or ``"desc"``.
            limit: Maximum number of rows to return (enables paging).
            offset: Number of rows to skip before the first returned row.

        Paging always uses a deterministic order: ``rowid`` is appended as a
        tiebreaker, because many files share a ``created_at`` (it only has
        one-second resolution) and without a tiebreaker SQLite may return tied
        rows in a different order on each query, so a row could appear on two
        pages or on none.

        Raises:
            ValueError: If ``sort_by`` or ``order`` is not an accepted value.
        """
        where_sql, params = self._file_filter(user_id, search)

        order_sql = ""
        if sort_by is not None or limit is not None:
            if order not in ("asc", "desc"):
                raise ValueError(f"order must be 'asc' or 'desc', got {order!r}")
            sort_key = sort_by or "date"
            if sort_key not in FILE_SORT_COLUMNS:
                raise ValueError(f"sort_by must be one of {sorted(FILE_SORT_COLUMNS)}, got {sort_by!r}")
            direction = order.upper()
            order_sql = f" ORDER BY {FILE_SORT_COLUMNS[sort_key]} {direction}, rowid {direction}"

        cursor = self.conn.cursor()
        cursor.row_factory = sqlite3.Row
        if sort_by == "type":
            # Refresh all matching PDFs before ORDER BY so a subtype update
            # cannot move a file across page boundaries as it is returned.
            pdf_filter = "(LOWER(extension) = '.pdf' OR media_type LIKE 'pdf%')"
            pdf_where = f"{where_sql} AND {pdf_filter}" if where_sql else f" WHERE {pdf_filter}"
            cursor.execute(
                f"SELECT id, storage_path, extension, media_type FROM {self.TABLE_NAME}{pdf_where}",  # nosec B608
                params,
            )
            for row in cursor.fetchall():
                self._refresh_pdf_media_type(dict(row))

        limit_sql = ""
        if limit is not None:
            limit_sql = " LIMIT ? OFFSET ?"
            params.extend([int(limit), int(offset)])
        cursor.execute(
            f"SELECT * FROM {self.TABLE_NAME}{where_sql}{order_sql}{limit_sql}",  # nosec B608
            tuple(params),
        )
        rows = [dict(row) for row in cursor.fetchall()]
        if sort_by == "type":
            return rows
        return [self._refresh_pdf_media_type(row) for row in rows]

    def count_files(self, user_id: str | None = None, *, search: str = "") -> int:
        """Count matching files before paging."""
        where, params = self._file_filter(user_id, search)
        return self.conn.execute(
            f"SELECT COUNT(*) FROM {self.TABLE_NAME}{where}", params,  # nosec B608
        ).fetchone()[0]

    def delete_file_metadata(self, file_id: str) -> None:
        """Delete the metadata record for a specific file.

        Args:
            file_id: The unique identifier of the file whose metadata
                should be deleted.
        """
        with self.conn:
            self.conn.execute(f"DELETE FROM {self.TABLE_NAME} WHERE id = ?", (file_id,))  # nosec B608

    def close(self) -> None:
        """Close the current thread's database connection."""
        if hasattr(self._local, 'conn') and self._local.conn:
            self._local.conn.close()
            self._local.conn = None
