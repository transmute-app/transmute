from typing import Literal

from fastapi import APIRouter, Depends, Query

from api.deps import (
    get_compression_db, get_compression_job_db, get_compression_relations_db,
    get_conversion_db, get_conversion_job_db, get_conversion_relations_db,
    get_current_active_user,
)
from api.pagination import build_pagination
from api.schemas import ConversionJobStatus, HistoryPage
from db.history import HistoryFilters, list_history, list_history_ids

router = APIRouter(prefix="/history", tags=["jobs"])
Mode = Literal["convert", "compress"]


def _tables(mode: Mode):
    if mode == "compress":
        return get_compression_job_db(), get_compression_db(), get_compression_relations_db()
    return get_conversion_job_db(), get_conversion_db(), get_conversion_relations_db()


def _filters(
    search: str = Query("", max_length=255),
    status: ConversionJobStatus | None = None,
    batch_id: str | None = Query(None, min_length=1, max_length=64),
) -> HistoryFilters:
    return HistoryFilters(search.strip(), status, batch_id)


@router.get("/{mode}/active-ids")
def get_active_ids(
    mode: Mode,
    filters: HistoryFilters = Depends(_filters),
    current_user: dict = Depends(get_current_active_user),
) -> list[str]:
    """Select matching queued and running jobs across all pages."""
    return list_history_ids(*_tables(mode), current_user["uuid"], filters, active=True)


@router.get("/{mode}/output-ids")
def get_output_ids(
    mode: Mode,
    filters: HistoryFilters = Depends(_filters),
    current_user: dict = Depends(get_current_active_user),
) -> list[str]:
    """Select matching completed outputs across all pages."""
    return list_history_ids(*_tables(mode), current_user["uuid"], filters, active=False)


@router.get("/{mode}", response_model=HistoryPage)
def get_history(
    mode: Mode,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=200),
    sort: Literal["date", "filename", "type", "size"] = "date",
    order: Literal["asc", "desc"] = "desc",
    grouped: bool = False,
    filters: HistoryFilters = Depends(_filters),
    current_user: dict = Depends(get_current_active_user),
):
    """Filter files before paging. With grouped=true each matching batch takes one slot."""
    jobs, outputs, relations = _tables(mode)
    owner = current_user["uuid"]
    rows, total, completed, active = list_history(
        jobs, outputs, relations, owner, page, limit, sort, order, filters, grouped,
    )
    # Jobs can enter a status filter during processing, even from an empty page.
    has_active = active > 0
    if filters.status and not has_active:
        has_active = jobs.count_jobs(owner, "queued") > 0 or jobs.count_jobs(owner, "running") > 0
    return {
        "entries": rows, "pagination": build_pagination(total, page, limit),
        "completed_count": completed, "active_count": active, "has_active_jobs": has_active,
    }
