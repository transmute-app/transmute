import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import get_current_active_user, get_default_formats_db
from api.routes.default_formats import router
from db import DefaultFormatsDB


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(DefaultFormatsDB, "DB_PATH", tmp_path / "formats.db")
    db = DefaultFormatsDB()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_default_formats_db] = lambda: db
    with TestClient(app) as client:
        yield client
    db.close()


def sign_in(client, role, user_id):
    client.app.dependency_overrides[get_current_active_user] = lambda: {
        "uuid": user_id, "role": role, "is_guest": role == "guest",
    }


def test_guest_defaults_are_shared_and_separate_from_personal_defaults(client):
    path = "/default-formats"
    guest = {"scope": "guest"}
    jpeg = {"input_format": "heic", "output_format": "jpeg"}
    png = {**jpeg, "output_format": "png"}

    sign_in(client, "admin", "admin-1")
    assert client.put(path, json=png).status_code == 200
    assert client.put(path, params=guest, json=jpeg).status_code == 200
    assert client.get(path).json()["defaults"] == [png]

    for user_id in ("guest-1", "guest-2"):
        sign_in(client, "guest", user_id)
        assert client.get(path).json()["defaults"] == [jpeg]
        for params in ({}, guest):
            assert client.put(path, params=params, json=png).status_code == 403
            assert client.delete(path + "/heic", params=params).status_code == 403

    sign_in(client, "member", "member-1")
    assert client.get(path).json()["defaults"] == []
    assert client.put(path, params=guest, json=png).status_code == 403
    assert client.delete(path + "/heic", params=guest).status_code == 403
    assert client.put(path, json=jpeg).status_code == 200

    sign_in(client, "admin", "admin-2")
    assert client.get(path, params=guest).json()["defaults"] == [jpeg]
    assert client.put(path, params=guest, json=png).status_code == 200
    sign_in(client, "guest", "guest-1")
    assert client.get(path).json()["defaults"] == [png]

    sign_in(client, "admin", "admin-2")
    assert client.delete(path + "/heic", params=guest).status_code == 200
    sign_in(client, "guest", "guest-2")
    assert client.get(path).json()["defaults"] == []
    sign_in(client, "member", "member-1")
    assert client.get(path).json()["defaults"] == [jpeg]
