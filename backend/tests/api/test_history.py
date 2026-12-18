from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import get_current_active_user
from api.routes import compression_jobs, history, jobs as conversion_jobs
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


def _job(jobs, id, user="owner", batch_id=None):
    fields = {"output_format": "png"} if isinstance(jobs, ConversionJobDB) else {"compression_level": "light"}
    jobs.insert_job({"id": id, "source_file_id": "removed-upload", "user_id": user,
                     "source_filename": id, "batch_id": batch_id, "source_size_bytes": 5, **fields})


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


def test_batches_span_pages_and_survive_completion_retry_and_reopening(tab):
    client, path, jobs, outputs, relations = tab
    for i in range(145):
        name = f"cove-{i:03}.jpg"
        _job(jobs, name, batch_id="first")
        jobs.mark_completed(name, f"out-{i}")
        _output(outputs, relations, f"out-{i}", name)
    for i in range(50):
        _job(jobs, f"winter-{i}", batch_id="second")
    jobs.mark_failed("winter-0", "invalid file")
    _job(jobs, "foreign", user="other", batch_id="first")
    _output(outputs, relations, "legacy", "legacy")
    with jobs.conn:
        jobs.conn.execute(f"UPDATE {jobs.TABLE_NAME} SET created_at='2025-01-01' WHERE batch_id='first'")
        jobs.conn.execute(f"UPDATE {jobs.TABLE_NAME} SET created_at='2025-01-02' WHERE batch_id='second'")
        jobs.conn.execute(f"UPDATE {outputs.TABLE_NAME} SET created_at='2024-12-01' WHERE id='legacy'")
    jobs.close()
    assert jobs.get_job("winter-0")["batch_id"] == "second"

    params = {"grouped": True, "limit": 1}
    page = client.get(path, params=params).json()
    assert page["pagination"]["total_items"] == 3
    assert page["completed_count"] == 146
    assert page["active_count"] == 49
    second = page["entries"][0]
    assert second["batch_id"] == "second"
    assert second["file_count"] == 50 and second["failed_count"] == 1
    assert len(second["active_ids"]) == 49
    assert jobs.retry_terminal_job("winter-0", "owner")
    assert client.get(path, params=params).json()["entries"][0]["failed_count"] == 0

    first = client.get(path, params={**params, "page": 2}).json()["entries"][0]
    assert first["batch_id"] == "first"
    assert first["submitted_at"] == "2025-01-01"
    assert first["file_count"] == 145
    assert set(first["output_ids"]) == {f"out-{i}" for i in range(145)}
    legacy = client.get(path, params={**params, "page": 3}).json()["entries"][0]
    assert legacy["id"] == "legacy" and legacy["batch_id"] is None

    details = client.get(path, params={"batch_id": "first", "page": 8}).json()
    assert len(details["entries"]) == 5
    assert details["pagination"]["total_items"] == 145
    assert all(row["batch_id"] == "first" for row in details["entries"])
    assert not details["has_active_jobs"]


def test_filtered_summaries_and_bulk_ids_share_the_same_scope(tab):
    client, path, jobs, outputs, relations = tab
    for name in ("100%_A.jpg", "100%_B.jpg", "1000-B.jpg"):
        _job(jobs, name, batch_id="one")
    _job(jobs, "100%_C.jpg", batch_id="two")
    _job(jobs, "100%_foreign.jpg", batch_id="one", user="other")
    jobs.mark_completed("100%_A.jpg", "result")
    _output(outputs, relations, "result", "100%_A.jpg")
    with jobs.conn:
        jobs.conn.execute(f"UPDATE {jobs.TABLE_NAME} SET created_at='2020-01-01' WHERE id='100%_A.jpg'")
    filters = {"search": "100%_", "batch_id": "one"}
    summary = client.get(path, params={**filters, "grouped": True}).json()
    assert summary["pagination"]["total_items"] == 1
    assert summary["entries"][0]["file_count"] == 2
    assert summary["entries"][0]["output_ids"] == ["result"]
    assert summary["entries"][0]["active_ids"] == ["100%_B.jpg"]
    assert client.get(f"{path}/output-ids", params=filters).json() == ["result"]
    assert client.get(f"{path}/active-ids", params=filters).json() == ["100%_B.jpg"]
    queued = {**filters, "status": "queued"}
    assert client.get(f"{path}/output-ids", params=queued).json() == []
    assert client.get(path, params={**queued, "grouped": True}).json()["entries"][0]["submitted_at"] == "2020-01-01"
    assert client.get(f"{path}/output-ids", params={"search": "a.PNG"}).json() == ["result"]
    done = {**filters, "status": "completed"}
    assert client.get(f"{path}/active-ids", params=done).json() == []
    result = client.get(path, params=done).json()
    assert result["has_active_jobs"] and result["active_count"] == 0
    assert client.get(path, params={"status": "bogus"}).status_code == 422


def test_submission_id_is_optional_validated_and_returned_by_job_routes(tab, monkeypatch):
    client, _, jobs, *_ = tab
    compress = isinstance(jobs, CompressionJobDB)
    routes = compression_jobs if compress else conversion_jobs
    dependency = routes.get_compression_job_db if compress else routes.get_conversion_job_db
    files = Mock()
    files.get_file_metadata.return_value = {
        "user_id": "owner", "storage_path": "/unused", "media_type": "jpg", "original_filename": "photo.jpg",
    }
    monkeypatch.setattr(routes, "validate_safe_path", lambda *args, **kwargs: None)
    if compress:
        monkeypatch.setattr(routes.compressor_registry, "get_compressor_for_format", lambda *_: Mock)
    else:
        monkeypatch.setattr(routes.registry, "get_converter_for_conversion", lambda *_: Mock)
    client.app.include_router(routes.router)
    client.app.dependency_overrides[dependency] = lambda: jobs
    client.app.dependency_overrides[routes.get_file_db] = lambda: files
    path = routes.router.prefix
    payload = {"id": "file"} if compress else {"id": "file", "output_format": "png"}
    assert client.post(path, json=payload).json()["batch_id"] is None
    assert client.post(path, json={**payload, "batch_id": ""}).status_code == 422
    assert client.post(path, json={**payload, "batch_id": "x" * 65}).status_code == 422
    result = client.post(path, json={**payload, "batch_id": "summer-photos"})
    assert result.status_code == 201
    assert result.json()["batch_id"] == "summer-photos"
    assert client.get(path).json()["jobs"][0]["batch_id"] == "summer-photos"
