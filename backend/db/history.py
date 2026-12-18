"""Read one ordered page of jobs and their completed outputs from the same snapshot."""
import sqlite3

from db import (
    CompressionDB, CompressionJobDB, CompressionRelationsDB,
    ConversionDB, ConversionJobDB, ConversionRelationsDB,
)


def _completed_from(
    outputs: ConversionDB | CompressionDB,
    relations: ConversionRelationsDB | CompressionRelationsDB,
) -> str:
    output_key = "compressed_file_id" if isinstance(outputs, CompressionDB) else "converted_file_id"
    return f"""
        FROM {relations.TABLE_NAME} r
        JOIN {outputs.TABLE_NAME} o ON o.id = r.{output_key} AND o.user_id = r.user_id
        WHERE r.user_id = :owner
    """


def list_output_ids(
    outputs: ConversionDB | CompressionDB,
    relations: ConversionRelationsDB | CompressionRelationsDB,
    user_id: str,
) -> list[str]:
    query = f"SELECT o.id {_completed_from(outputs, relations)}"  # nosec B608
    with outputs.conn as conn:
        return [row[0] for row in conn.execute(query, {"owner": user_id})]


def list_active_ids(jobs: ConversionJobDB | CompressionJobDB, user_id: str) -> list[str]:
    with jobs.conn as conn:
        rows = conn.execute(
            f"SELECT id FROM {jobs.TABLE_NAME} WHERE user_id = ? AND status IN ('queued', 'running')",  # nosec B608
            (user_id,),
        )
        return [row[0] for row in rows]


def list_history(
    jobs: ConversionJobDB | CompressionJobDB,
    outputs: ConversionDB | CompressionDB,
    relations: ConversionRelationsDB | CompressionRelationsDB,
    user_id: str, page: int, limit: int, sort: str, order: str,
) -> tuple[list[dict], int, int, int]:
    compress = isinstance(outputs, CompressionDB)
    completed = _completed_from(outputs, relations)
    unfinished = f"FROM {jobs.TABLE_NAME} WHERE user_id = :owner AND status != 'completed'"
    sort_column = {
        "date": "created_at",
        "filename": "source_filename COLLATE NOCASE",
        "size": "source_size_bytes",
        "type": "compression_level COLLATE NOCASE" if compress else "media_type COLLATE NOCASE",
    }[sort]
    direction = {"desc": "DESC", "asc": "ASC"}[order]
    media_type = "source_media_type" if compress else "output_format"
    extension = "source_extension" if compress else "'.' || ltrim(output_format, '.')"
    query = f"""
        SELECT * FROM (
            SELECT id, status, error_message, source_file_id,
                   COALESCE(NULLIF(source_filename, ''), source_file_id) AS source_filename,
                   source_media_type, source_extension, COALESCE(source_size_bytes, 0) AS source_size_bytes,
                   source_filename AS original_filename, {media_type} AS media_type,
                   {extension} AS extension, 0 AS size_bytes, created_at,
                   {'NULL' if compress else 'quality'} AS quality,
                   {'compression_level' if compress else 'NULL'} AS compression_level,
                   0 AS kind_order, rowid AS tie
            {unfinished}
            UNION ALL
            SELECT o.id, 'completed', NULL, r.original_file_id,
                   COALESCE(NULLIF(r.original_filename, ''), o.original_filename),
                   COALESCE(r.original_media_type, o.media_type), COALESCE(r.original_extension, o.extension),
                   COALESCE(r.original_size_bytes, o.size_bytes, 0),
                   o.original_filename, o.media_type, o.extension, o.size_bytes, o.created_at,
                   {'NULL' if compress else 'o.quality'}, {'o.compression_level' if compress else 'NULL'},
                   1, r.rowid
            {completed}
        )
        ORDER BY {sort_column} {direction}, kind_order, tie DESC
        LIMIT :limit OFFSET :offset
    """  # nosec B608
    with jobs.conn as conn:
        conn.execute("BEGIN")
        cursor = conn.cursor()
        cursor.row_factory = sqlite3.Row
        params = {"owner": user_id}
        counts = cursor.execute(f"""
            SELECT COUNT(*) AS unfinished, (SELECT COUNT(*) {completed}) AS completed,
                   COUNT(*) FILTER (WHERE status IN ('queued', 'running')) AS active
            {unfinished}
        """, params).fetchone()
        total = counts["unfinished"] + counts["completed"]
        offset = (page - 1) * limit
        rows = []
        if offset < total:
            rows = [dict(row) for row in cursor.execute(query, {**params, "limit": limit, "offset": offset})]
        return rows, total, counts["completed"], counts["active"]
