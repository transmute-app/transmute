import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import get_current_active_user
from api.routes import compression_jobs, jobs
from db import CompressionJobDB, ConversionJobDB


@pytest.mark.parametrize("routes,db_type,dependency", [
    (jobs, ConversionJobDB, jobs.get_conversion_job_db),
    (compression_jobs, CompressionJobDB, compression_jobs.get_compression_job_db),
])
def test_running_cancel_and_retry_are_attempt_scoped(tmp_path, monkeypatch, routes, db_type, dependency):
    monkeypatch.setattr(db_type, "DB_PATH", tmp_path / "jobs.db")
    db = db_type()
    db.insert_job({"id": "job", "source_file_id": "src", "user_id": "owner", "output_format": "png"})
    original = db.claim_next_queued_job()["attempt_id"]
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[dependency] = lambda: db
    path = f"{routes.router.prefix}/job/cancel"
    with TestClient(app) as client:
        app.dependency_overrides[get_current_active_user] = lambda: {"uuid": "other"}
        assert client.post(path).status_code == 404
        app.dependency_overrides[get_current_active_user] = lambda: {"uuid": "owner"}
        result = client.post(path)
        assert result.status_code == 200
        assert result.json()["status"] == "cancelled"
        assert "attempt_id" not in result.json()
        assert client.post(path).status_code == 409

        assert db.retry_terminal_job("job", "owner")
        retry = db.claim_next_queued_job()["attempt_id"]
        assert retry != original
        assert not db.reserve_output("job", original, "old")
        db.mark_completed("job", "old", attempt_id=original)
        db.mark_failed("job", "old", attempt_id=original)
        assert db.get_job("job")["status"] == "running"

        # Once publication wins, cancellation must not report success.
        assert db.reserve_output("job", retry, "new")
        assert client.post(path).status_code == 409
        db.mark_completed("job", "new", attempt_id=retry)
        assert db.get_job("job")["output_file_id"] == "new"
        assert client.post(path).status_code == 409
    db.close()


@pytest.mark.parametrize("routes,db_type,dependency", [
    (jobs, ConversionJobDB, jobs.get_conversion_job_db),
    (compression_jobs, CompressionJobDB, compression_jobs.get_compression_job_db),
])
def test_batch_cancel_only_changes_selected_cancellable_jobs(tmp_path, monkeypatch, routes, db_type, dependency):
    monkeypatch.setattr(db_type, "DB_PATH", tmp_path / "jobs.db")
    db = db_type()
    for job_id in ["publishing", "running", "queued", "done", "failed", "untouched", "foreign"]:
        db.insert_job({"id": job_id, "source_file_id": "src", "output_format": "png",
                       "user_id": "other" if job_id == "foreign" else "owner"})
    publishing = db.claim_next_queued_job()
    assert db.reserve_output("publishing", publishing["attempt_id"], "reserved")
    running = db.claim_next_queued_job()
    db.mark_completed("done", "output")
    db.mark_failed("failed", "error")
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[dependency] = lambda: db
    app.dependency_overrides[get_current_active_user] = lambda: {"uuid": "owner"}
    path = f"{routes.router.prefix}/cancel"
    ids = ["running", "queued", "queued", "done", "failed", "publishing", "foreign", "unknown"]
    with TestClient(app) as client:
        assert client.post(path, json={"job_ids": []}).status_code == 422
        result = client.post(path, json={"job_ids": ids})
        assert result.status_code == 200
        assert sorted(result.json()) == ["queued", "running"]
        assert client.post(path, json={"job_ids": ids}).json() == []
    assert {job["id"]: job["status"] for job in db.list_jobs()} == {
        "publishing": "running", "running": "cancelled", "queued": "cancelled",
        "done": "completed", "failed": "failed", "untouched": "queued", "foreign": "queued",
    }
    assert db.get_job("running")["attempt_id"] is None
    assert not db.reserve_output("running", running["attempt_id"], "stale")
    assert db.retry_terminal_job("running", "owner")
    db.close()
