"""HTTP-level tests for GET /api/files sorting and pagination."""
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import get_current_active_user, get_file_db
from api.routes import files as files_routes
from db import FileDB

USER = {"uuid": "user-a", "disabled": False}


@pytest.fixture
def client(monkeypatch, tmp_path):
    # A file database, not ":memory:": FastAPI runs sync routes in worker
    # threads, and FileDB keeps one connection per thread.
    monkeypatch.setattr(FileDB, "DB_PATH", str(tmp_path / "files.db"))
    db = FileDB()

    app = FastAPI()
    app.include_router(files_routes.router, prefix="/api")
    app.dependency_overrides[get_file_db] = lambda: db
    app.dependency_overrides[get_current_active_user] = lambda: USER
    app.state.db = db
    yield TestClient(app)
    db.close()


def _add(db, name, *, size=1, media_type="png", user="user-a"):
    db.insert_file_metadata({
        "id": str(uuid.uuid4()),
        "storage_path": f"/data/uploads/{name}",
        "original_filename": name,
        "media_type": media_type,
        "extension": ".png",
        "size_bytes": size,
        "sha256_checksum": "x",
        "user_id": user,
    })


def _names(resp):
    return [f["original_filename"] for f in resp.json()["files"]]


def test_no_params_returns_everything_in_the_old_order(client):
    for name in ("c.png", "a.png", "b.png"):
        _add(client.app.state.db, name)

    resp = client.get("/api/files")

    assert resp.status_code == 200
    assert _names(resp) == ["c.png", "a.png", "b.png"]
    assert resp.json()["pagination"] == {
        "total_items": 3, "total_pages": 1, "current_page": 1,
        "limit": None, "has_next": False, "has_prev": False,
    }


def test_no_files_is_an_empty_list_with_zero_pages(client):
    resp = client.get("/api/files", params={"limit": 10})

    assert resp.status_code == 200
    assert resp.json()["files"] == []
    assert resp.json()["pagination"]["total_pages"] == 0
    assert resp.json()["pagination"]["has_next"] is False


def test_first_middle_and_last_page(client):
    for i in range(5):
        _add(client.app.state.db, f"f{i}", size=i)
    params = {"limit": 2, "sort": "size", "order": "asc"}

    first = client.get("/api/files", params={**params, "page": 1})
    middle = client.get("/api/files", params={**params, "page": 2})
    last = client.get("/api/files", params={**params, "page": 3})

    assert _names(first) == ["f0", "f1"]
    assert _names(middle) == ["f2", "f3"]
    assert _names(last) == ["f4"]
    assert first.json()["pagination"] == {
        "total_items": 5, "total_pages": 3, "current_page": 1,
        "limit": 2, "has_next": True, "has_prev": False,
    }
    assert middle.json()["pagination"]["has_next"] is True
    assert middle.json()["pagination"]["has_prev"] is True
    assert last.json()["pagination"]["has_next"] is False
    assert last.json()["pagination"]["has_prev"] is True


def test_exact_multiple_of_page_size(client):
    for i in range(4):
        _add(client.app.state.db, f"f{i}")

    resp = client.get("/api/files", params={"limit": 2, "page": 2})

    assert len(resp.json()["files"]) == 2
    assert resp.json()["pagination"]["total_pages"] == 2
    assert resp.json()["pagination"]["has_next"] is False


def test_page_past_the_end_is_empty_not_an_error(client):
    _add(client.app.state.db, "only")

    resp = client.get("/api/files", params={"limit": 5, "page": 9})

    assert resp.status_code == 200
    assert resp.json()["files"] == []
    assert resp.json()["pagination"]["total_items"] == 1
    assert resp.json()["pagination"]["current_page"] == 9
    assert resp.json()["pagination"]["has_next"] is False


def test_only_the_current_users_files_are_listed_and_counted(client):
    db = client.app.state.db
    for i in range(3):
        _add(db, f"mine{i}")
        _add(db, f"theirs{i}", user="user-b")

    resp = client.get("/api/files", params={"limit": 10})

    assert len(resp.json()["files"]) == 3
    assert resp.json()["pagination"]["total_items"] == 3


def test_sort_by_filename_ignores_case(client):
    for name in ("banana.png", "Apple.png", "cherry.png"):
        _add(client.app.state.db, name)

    resp = client.get("/api/files", params={"sort": "filename", "order": "asc"})

    assert _names(resp) == ["Apple.png", "banana.png", "cherry.png"]


def test_each_file_still_carries_compatible_formats(client):
    _add(client.app.state.db, "pic.png", media_type="png")

    resp = client.get("/api/files", params={"limit": 5})

    assert "compatible_formats" in resp.json()["files"][0]


@pytest.mark.parametrize("original_filename,expected", [
    (".env", "env.json"),
    ("settings.env", "settings.json"),
])
def test_build_zip_entry_name_for_converted_env_file(original_filename, expected):
    metadata = {
        "original_filename": original_filename,
        "extension": ".json",
        "storage_path": "/data/outputs/converted.json",
    }
    assert files_routes.build_zip_entry_name(metadata, True) == expected


def test_list_files_filters_audio_targets_for_video_only_3gp(client, monkeypatch, tmp_path):
    from converters.ffmpeg_convert import FFmpegConverter

    if "FFmpegConverter" not in files_routes.converter_registry.converters:
        monkeypatch.setitem(files_routes.converter_registry.converters, "FFmpegConverter", FFmpegConverter)
        monkeypatch.setitem(
            files_routes.converter_registry.input_format_map,
            "3gp",
            [*files_routes.converter_registry.input_format_map.get("3gp", []), FFmpegConverter],
        )

    sample = tmp_path / "video_only.3gp"
    sample.write_bytes(b"3gp bytes")
    monkeypatch.setattr(
        FFmpegConverter,
        "_probe_file_media_data",
        classmethod(lambda cls, path: {"streams": [{"codec_type": "video", "codec_name": "h264"}]}),
    )
    client.app.state.db.insert_file_metadata({
        "id": str(uuid.uuid4()),
        "storage_path": str(sample),
        "original_filename": "video_only.3gp",
        "media_type": "3gp",
        "extension": ".3gp",
        "size_bytes": 9,
        "sha256_checksum": "x",
        "user_id": USER["uuid"],
    })

    resp = client.get("/api/files", params={"limit": 5})
    assert resp.status_code == 200
    compat = resp.json()["files"][0]["compatible_formats"]
    assert "mp4" in compat
    assert "aac" not in compat
    assert "mp3" not in compat


@pytest.mark.parametrize("params", [
    {"limit": 0},
    {"limit": -1},
    {"limit": files_routes.MAX_PAGE_SIZE + 1},
    {"limit": 10, "page": 0},
    {"sort": "storage_path"},
    {"sort": "date; DROP TABLE x"},
    {"order": "sideways"},
])
def test_invalid_parameters_are_rejected(client, params):
    assert client.get("/api/files", params=params).status_code == 422


def test_search_and_select_all_share_literal_filter_and_owner(client, monkeypatch):
    db = client.app.state.db
    _add(db, "Photo_50%.png")
    _add(db, "photo_50% edited.png")
    _add(db, "photoX500.png")
    _add(db, "photo_50%.png", user="user-b")

    params = {"search": " PHOTO_50% ", "sort": "type", "limit": 1}
    pages = [client.get("/api/files", params={**params, "page": n}).json() for n in (1, 2)]
    assert pages[0]["pagination"]["total_items"] == 2
    assert pages[0]["pagination"]["total_pages"] == 2
    matches = [page["files"][0] for page in pages]
    assert {file["original_filename"] for file in matches} == {"Photo_50%.png", "photo_50% edited.png"}

    def unexpected_probe(*args, **kwargs):
        pytest.fail("Selecting IDs should not inspect conversion options")

    monkeypatch.setattr(files_routes.converter_registry, "get_compatible_formats_and_qualities", unexpected_probe)
    ids = client.get("/api/files/ids", params={"search": params["search"]}).json()
    assert set(ids) == {file["id"] for file in matches}
    assert len(client.get("/api/files/ids").json()) == 3
    assert client.get("/api/files/ids", params={"search": "unknown"}).json() == []
