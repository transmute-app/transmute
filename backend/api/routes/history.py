from typing import Literal

from fastapi import APIRouter, Depends, Query

from api.deps import (
    get_compression_db, get_compression_job_db, get_compression_relations_db,
    get_conversion_db, get_conversion_job_db, get_conversion_relations_db,
    get_current_active_user,
)
from api.pagination import build_pagination
from api.schemas import HistoryPage
from db.history import list_history

router = APIRouter(prefix="/history", tags=["jobs"])


@router.get("/{mode}", response_model=HistoryPage)
def get_history(
    mode: Literal["convert", "compress"],
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=200),
    sort: Literal["date", "filename", "type", "size"] = "date",
    order: Literal["asc", "desc"] = "desc",
    current_user: dict = Depends(get_current_active_user),
):
    """Page the current user's Jobs tab. Each completed output replaces its queue entry."""
    if mode == "compress":
        tables = get_compression_job_db(), get_compression_db(), get_compression_relations_db()
    else:
        tables = get_conversion_job_db(), get_conversion_db(), get_conversion_relations_db()
    rows, total, active = list_history(*tables, current_user["uuid"], page, limit, sort, order)
    return {"entries": rows, "pagination": build_pagination(total, page, limit), "has_active_jobs": active}
