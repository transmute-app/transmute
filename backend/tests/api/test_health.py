import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import health


@pytest.mark.parametrize("failure", [None, "database", "storage"])
def test_readiness_returns_only_component_statuses(tmp_path, monkeypatch, failure):
    db_path = tmp_path / "missing" / "private.db" if failure == "database" else ":memory:"
    upload_dir = tmp_path / "private-uploads"
    if failure == "storage":
        upload_dir.touch()  # A file prevents creation of the upload directory.

    monkeypatch.setattr(health, "DB_PATH", db_path)
    monkeypatch.setattr(health, "UPLOAD_DIR", upload_dir)
    app = FastAPI()
    app.include_router(health.router, prefix="/api")

    with TestClient(app) as client:
        response = client.get("/api/health/ready")

    checks = {"database": "ok", "storage": "ok"}
    if failure:
        checks[failure] = "error"
        assert response.status_code == 503
        assert response.json() == {"detail": {"status": "not_ready", "checks": checks}}
    else:
        assert response.status_code == 200
        assert response.json() == {"status": "ready", "checks": checks}
