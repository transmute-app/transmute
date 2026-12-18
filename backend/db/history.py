"""Read one ordered page of jobs and their completed outputs from the same snapshot."""
import json
import sqlite3
from dataclasses import dataclass

from db import (
    CompressionDB, CompressionJobDB, CompressionRelationsDB,
    ConversionDB, ConversionJobDB, ConversionRelationsDB,
)


@dataclass(frozen=True)
class HistoryFilters:
    search: str = ""
    status: str | None = None
    batch_id: str | None = None


def _history_query(
    jobs: ConversionJobDB | CompressionJobDB,
    outputs: ConversionDB | CompressionDB,
    relations: ConversionRelationsDB | CompressionRelationsDB,
    user_id: str,
    filters: HistoryFilters,
) -> tuple[str, dict]:
    """Use the same visible rows for paging, counts and cross-page selections."""
    compress = isinstance(outputs, CompressionDB)
    output_key = "compressed_file_id" if compress else "converted_file_id"
    media_type = "source_media_type" if compress else "output_format"
    extension = "source_extension" if compress else "'.' || ltrim(output_format, '.')"
    params = {"owner": user_id}
    clauses = []
    if filters.search:
        clauses.append("""(instr(lower(source_filename), lower(:search)) > 0
                        OR instr(lower(original_filename), lower(:search)) > 0
                        OR instr(lower(substr(source_filename, 1, length(source_filename) - length(source_extension))
                                       || extension), lower(:search)) > 0)""")
        params["search"] = filters.search
    if filters.status:
        clauses.append("status = :status")
        params["status"] = filters.status
    if filters.batch_id is not None:
        clauses.append("batch_id = :batch_id")
        params["batch_id"] = filters.batch_id
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    # Keep outputs created before the queue existed. Only a matching owner's
    # completed job can supply the submission date and batch of an output.
    query = f"""
        WITH history AS (
            SELECT id, status, error_message, source_file_id,
                   COALESCE(NULLIF(source_filename, ''), source_file_id) AS source_filename,
                   source_media_type, source_extension, COALESCE(source_size_bytes, 0) AS source_size_bytes,
                   source_filename AS original_filename, {media_type} AS media_type,
                   {extension} AS extension, 0 AS size_bytes, created_at,
                   {'NULL' if compress else 'quality'} AS quality,
                   {'compression_level' if compress else 'NULL'} AS compression_level,
                   batch_id, 0 AS kind_order, rowid AS tie
            FROM {jobs.TABLE_NAME} WHERE user_id = :owner AND status != 'completed'
            UNION ALL
            SELECT o.id, 'completed', NULL, r.original_file_id,
                   COALESCE(NULLIF(r.original_filename, ''), o.original_filename),
                   COALESCE(r.original_media_type, o.media_type), COALESCE(r.original_extension, o.extension),
                   COALESCE(r.original_size_bytes, o.size_bytes, 0),
                   o.original_filename, o.media_type, o.extension, o.size_bytes, o.created_at,
                   {'NULL' if compress else 'o.quality'}, {'o.compression_level' if compress else 'NULL'},
                   j.batch_id, 1, r.rowid
            FROM {relations.TABLE_NAME} r
            JOIN {outputs.TABLE_NAME} o ON o.id = r.{output_key} AND o.user_id = r.user_id
            LEFT JOIN {jobs.TABLE_NAME} j ON j.output_file_id = o.id AND j.user_id = o.user_id
                                          AND j.status = 'completed'
            WHERE r.user_id = :owner
        ), matches AS (
            SELECT * FROM history {where}
        )
    """  # nosec B608
    return query, params


def list_history_ids(jobs, outputs, relations, user_id: str, filters: HistoryFilters, *, active: bool) -> list[str]:
    query, params = _history_query(jobs, outputs, relations, user_id, filters)
    query += "SELECT id FROM matches WHERE "
    query += "status IN ('queued', 'running')" if active else "status = 'completed'"
    with jobs.conn as conn:
        return [row[0] for row in conn.execute(query, params)]


def list_history(
    jobs: ConversionJobDB | CompressionJobDB,
    outputs: ConversionDB | CompressionDB,
    relations: ConversionRelationsDB | CompressionRelationsDB,
    user_id: str, page: int, limit: int, sort: str, order: str,
    filters: HistoryFilters = HistoryFilters(), grouped: bool = False,
) -> tuple[list[dict], int, int, int]:
    query, params = _history_query(jobs, outputs, relations, user_id, filters)
    sort_column = {
        "date": "created_at",
        "filename": "source_filename COLLATE NOCASE",
        "size": "source_size_bytes",
        "type": "compression_level COLLATE NOCASE" if isinstance(outputs, CompressionDB) else "media_type COLLATE NOCASE",
    }[sort]
    direction = {"desc": "DESC", "asc": "ASC"}[order]
    # Single files keep their own keys even when submitted in the same second.
    group_key = "COALESCE('batch:' || batch_id, kind_order || ':' || tie)"
    count = f"COUNT(DISTINCT {group_key})" if grouped else "COUNT(*)"
    if grouped:
        # Only singleton rows use the individual file columns. For a batch,
        # return the summary and selectable IDs, leaving file details paged.
        # The submission date includes earlier jobs hidden by the filters.
        sort_column = {
            "date": "first_submission",
            "filename": "first_filename COLLATE NOCASE",
            "size": "SUM(source_size_bytes)",
            "type": f"MIN({sort_column})",
        }[sort]
        page_query = f"""
            SELECT *, COUNT(*) AS file_count,
                   CASE WHEN batch_id IS NULL THEN created_at ELSE (
                       SELECT MIN(j.created_at) FROM {jobs.TABLE_NAME} j
                       WHERE j.user_id = :owner AND j.batch_id = matches.batch_id
                   ) END AS first_submission,
                   MIN(source_filename COLLATE NOCASE) AS first_filename,
                   SUM(status = 'running') AS running_count,
                   SUM(status = 'failed') AS failed_count,
                   SUM(status = 'cancelled') AS cancelled_count,
                   json_group_array(id) FILTER (WHERE status = 'completed') AS output_ids,
                   json_group_array(id) FILTER (WHERE status IN ('queued', 'running')) AS active_ids
            FROM matches GROUP BY {group_key}
            ORDER BY {sort_column} {direction}, MIN(kind_order), MAX(tie) DESC, batch_id
        """  # nosec B608
    else:
        page_query = f"SELECT * FROM matches ORDER BY {sort_column} {direction}, kind_order, tie DESC"  # nosec B608

    with jobs.conn as conn:
        conn.execute("BEGIN")
        cursor = conn.cursor()
        cursor.row_factory = sqlite3.Row
        # count is one of the two fixed aggregate expressions above.
        total, completed, active = cursor.execute(query + f"""
            SELECT {count}, COUNT(*) FILTER (WHERE status = 'completed'),
                   COUNT(*) FILTER (WHERE status IN ('queued', 'running'))
            FROM matches
        """, params).fetchone()  # nosec B608
        offset = (page - 1) * limit
        rows = []
        if offset < total:
            sql = query + page_query + " LIMIT :limit OFFSET :offset"
            for row in cursor.execute(sql, {**params, "limit": limit, "offset": offset}):
                if grouped and row["batch_id"] is not None:
                    rows.append({
                        "batch_id": row["batch_id"], "submitted_at": row["first_submission"],
                        "source_filename": row["first_filename"], "file_count": row["file_count"],
                        "running_count": row["running_count"], "failed_count": row["failed_count"],
                        "cancelled_count": row["cancelled_count"], "output_ids": json.loads(row["output_ids"]),
                        "active_ids": json.loads(row["active_ids"]),
                    })
                else:
                    rows.append(dict(row))
        return rows, total, completed, active
