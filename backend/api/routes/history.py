from typing import Literal

from fastapi import APIRouter, Depends, Query

from api.deps import (
    get_compression_db, get_compression_job_db, get_compression_relations_db,
    get_conversion_db, get_conversion_job_db, get_conversion_relations_db,
    get_current_active_user,
)
from api.pagination import build_pagination
from api.schemas import HistoryPage
from db.history import list_active_ids, list_history, list_output_ids

router = APIRouter(prefix="/history", tags=["jobs"])


def _output_tables(mode: Literal["convert", "compress"]):
    if mode == "compress":
        return get_compression_db(), get_compression_relations_db()
    return get_conversion_db(), get_conversion_relations_db()


def _job_table(mode: Literal["convert", "compress"]):
    return get_compression_job_db() if mode == "compress" else get_conversion_job_db()


@router.get("/{mode}/active-ids")
def get_active_ids(
    mode: Literal["convert", "compress"],
    current_user: dict = Depends(get_current_active_user),
) -> list[str]:
    """Select queued and running jobs across all pages of the current user's Jobs tab."""
    return list_active_ids(_job_table(mode), current_user["uuid"])


@router.get("/{mode}/output-ids")
def get_output_ids(
    mode: Literal["convert", "compress"],
    current_user: dict = Depends(get_current_active_user),
) -> list[str]:
    """Select completed outputs across all pages of the current user's Jobs tab."""
    return list_output_ids(*_output_tables(mode), current_user["uuid"])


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
    rows, total, completed, active = list_history(
        _job_table(mode), *_output_tables(mode), current_user["uuid"], page, limit, sort, order,
    )
    return {
        "entries": rows, "pagination": build_pagination(total, page, limit),
        "completed_count": completed, "active_count": active, "has_active_jobs": active > 0,
    }
