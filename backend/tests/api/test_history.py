import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import get_current_active_user
from api.routes import history
from db import (
    CompressionDB, CompressionJobDB, CompressionRelationsDB,
    ConversionDB, ConversionJobDB, ConversionRelationsDB,
)


@pytest.fixture(params=["convert", "compress"])
def tab(request, tmp_path, monkeypatch):
    compress = request.param == "compress"
    prefix = "compression" if compress else "conversion"
    classes = (CompressionJobDB, CompressionDB, CompressionRelationsDB) if compress else (
        ConversionJobDB, ConversionDB, ConversionRelationsDB)
    tables = []
    for suffix, cls in zip(("job_db", "db", "relations_db"), classes):
        monkeypatch.setattr(cls, "DB_PATH", str(tmp_path / "history.db"))
        db = cls()
        tables.append(db)
        monkeypatch.setattr(history, f"get_{prefix}_{suffix}", lambda db=db: db)

    app = FastAPI()
    app.include_router(history.router)
    app.dependency_overrides[get_current_active_user] = lambda: {"uuid": "owner"}
    with TestClient(app) as client:
        yield client, f"/history/{request.param}", *tables
    for db in tables:
        db.conn.close()


def _job(jobs, id, user="owner"):
    fields = {"output_format": "png"} if isinstance(jobs, ConversionJobDB) else {"compression_level": "light"}
    jobs.insert_job({"id": id, "source_file_id": "removed-upload", "user_id": user,
                     "source_filename": id, "source_size_bytes": 5, **fields})


def _output(outputs, relations, id, name, user="owner", relation_user=None):
    outputs.insert_file_metadata({
        "id": id, "storage_path": "/unused", "original_filename": name, "media_type": "png",
        "extension": ".png", "size_bytes": 8, "sha256_checksum": "x", "user_id": user,
        **({"compression_level": "max"} if isinstance(outputs, CompressionDB) else {"quality": "high"}),
    })
    metadata = {"original_file_id": "removed-upload", "original_filename": name,
                "original_media_type": "jpg", "original_extension": ".jpg",
                "original_size_bytes": 10, "user_id": relation_user or user}
    if isinstance(outputs, CompressionDB):
        relations.insert_compression_relation({**metadata, "compressed_file_id": id})
    else:
        relations.insert_conversion_relation({**metadata, "converted_file_id": id})


def test_jobs_and_outputs_share_one_order_and_count(tab):
    client, path, jobs, outputs, relations = tab
    _job(jobs, "C")
    _job(jobs, "A")
    jobs.mark_completed("A", "result")
    _output(outputs, relations, "result", "a")
    _output(outputs, relations, "old-result", "b")  # Output predating the queue.
    _job(jobs, "someone-elses-job", user="other")
    _output(outputs, relations, "someone-elses-output", "d", user="other")
    _output(outputs, relations, "wrong-owner", "e", user="other", relation_user="owner")

    first = client.get(path, params={"page": 1, "limit": 2, "sort": "filename", "order": "asc"}).json()
    assert [entry["id"] for entry in first["entries"]] == ["result", "old-result"]
    assert first["entries"][0]["source_media_type"] == "jpg"
    assert first["pagination"] == {"current_page": 1, "total_items": 3, "total_pages": 2,
                                   "limit": 2, "has_next": True, "has_prev": False}
    assert first["completed_count"] == 2
    assert sorted(client.get(f"{path}/output-ids").json()) == ["old-result", "result"]
    assert first["has_active_jobs"] is True  # Active job lives on page two.
    assert first["active_count"] == 1
    assert client.get(f"{path}/active-ids").json() == ["C"]
    second = client.get(path, params={"page": 2, "limit": 2, "sort": "filename", "order": "asc"}).json()
    assert [entry["id"] for entry in second["entries"]] == ["C"]
    assert second["entries"][0]["status"] == "queued"
    jobs.mark_failed("C", "example error")
    last = client.get(path, params={"sort": "size", "order": "asc"}).json()
    assert last["entries"][0]["error_message"] == "example error"
    assert last["has_active_jobs"] is False
    assert last["active_count"] == 0
    assert client.get(f"{path}/active-ids").json() == []


def test_newest_first_and_ties_across_page_boundaries(tab):
    client, path, jobs, outputs, relations = tab
    for id in ("first", "second"):
        _job(jobs, id)
    _output(outputs, relations, "newest", "file")
    with jobs.conn:
        jobs.conn.execute(f"UPDATE {jobs.TABLE_NAME} SET created_at = '2025-01-01'")
        jobs.conn.execute(f"UPDATE {outputs.TABLE_NAME} SET created_at = '2025-01-02'")
    ids = [client.get(path, params={"page": n, "limit": 1}).json()["entries"][0]["id"] for n in (1, 2, 3)]
    assert ids == ["newest", "second", "first"]
    past_end = client.get(path, params={"page": 4, "limit": 1}).json()
    assert past_end["entries"] == []
    assert past_end["pagination"]["total_pages"] == 3


def test_type_sort_uses_the_column_displayed_by_each_tab(tab):
    client, path, jobs, outputs, relations = tab
    _job(jobs, "job")
    _output(outputs, relations, "output", "file")
    if isinstance(outputs, ConversionDB):
        with jobs.conn:
            jobs.conn.execute(f"UPDATE {jobs.TABLE_NAME} SET output_format = 'SVG'")
        expected = "output"  # png before SVG
    else:
        expected = "job"  # light before max
    result = client.get(path, params={"sort": "type", "order": "asc", "limit": 1}).json()
    assert result["entries"][0]["id"] == expected


def test_empty_and_invalid_pages(tab):
    client, path, *_ = tab
    result = client.get(path).json()
    assert result["entries"] == []
    assert result["completed_count"] == 0
    assert client.get(f"{path}/output-ids").json() == []
    assert result["pagination"]["total_pages"] == 0
    assert result["has_active_jobs"] is False
    for params in ({"page": 0}, {"limit": 201}, {"sort": "bad"}, {"order": "bad"}):
        assert client.get(path, params=params).status_code == 422
