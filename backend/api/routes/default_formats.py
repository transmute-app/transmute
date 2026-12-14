from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from db import DefaultFormatsDB
from api.deps import get_current_active_user, get_default_formats_db
from api.schemas import DefaultFormatMapping, DefaultFormatListResponse
from core import media_type_aliases

router = APIRouter(prefix="/default-formats", tags=["default-formats"])


# User IDs are UUIDs. This reserved owner keeps instance defaults independent
# of any individual admin or expiring guest session.
_GUEST_DEFAULTS_OWNER = "instance:guests"


def _read_owner(
    scope: Literal["current", "guest"] = "current",
    current_user: dict = Depends(get_current_active_user),
) -> str:
    if scope == "guest" or current_user["is_guest"]:
        return _GUEST_DEFAULTS_OWNER
    return current_user["uuid"]


def _write_owner(
    current_user: dict = Depends(get_current_active_user),
    owner: str = Depends(_read_owner),
) -> str:
    if owner == _GUEST_DEFAULTS_OWNER and (current_user["is_guest"] or current_user["role"] != "admin"):
        raise HTTPException(status_code=403, detail="Only admins can change guest default formats")
    return owner


@router.get(
    "",
    summary="Get all default format mappings",
    responses={
        200: {
            "model": DefaultFormatListResponse,
            "description": "List of default format mappings"
        }
    }
)
def get_default_formats(
    db: DefaultFormatsDB = Depends(get_default_formats_db),
    owner: str = Depends(_read_owner),
):
    """Return personal defaults for accounts and instance defaults for guest sessions."""
    return {"defaults": db.get_all(owner), "aliases": media_type_aliases}


@router.put(
    "",
    summary="Set a default format mapping",
    responses={
        200: {
            "model": DefaultFormatMapping,
            "description": "The created or updated mapping"
        }
    }
)
def upsert_default_format(
    mapping: DefaultFormatMapping,
    db: DefaultFormatsDB = Depends(get_default_formats_db),
    owner: str = Depends(_write_owner),
):
    """Create or update a default output format for a given input format."""
    return db.upsert(owner, mapping.input_format, mapping.output_format)


@router.delete(
    "/{input_format}",
    summary="Delete a default format mapping",
    responses={
        200: {"description": "Mapping deleted"},
        404: {"description": "Mapping not found"}
    }
)
def delete_default_format(
    input_format: str,
    db: DefaultFormatsDB = Depends(get_default_formats_db),
    owner: str = Depends(_write_owner),
):
    """Remove a default format mapping for the given input format."""
    if not db.delete(owner, input_format):
        raise HTTPException(status_code=404, detail=f"No default mapping for '{input_format}'")
    return {"message": f"Default mapping for '{input_format}' deleted"}
