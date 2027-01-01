"""Compressed files must be removed wherever converted files are, on real SQLite storage."""
import threading
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import db
from api import deps
from api.routes import users as users_routes
from background.cleanup import file_cleanup_task

USER = "user-a"
OTHER = "user-b"


@pytest.fixture
def store(safe_path_test_settings, tmp_path, monkeypatch):
    for database in vars(db).values():
        if hasattr(database, "DB_PATH"):
            monkeypatch.setattr(database, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr("background.cleanup.chunk_cleanup_logic", lambda: None)
    users, files, relations = db.UserDB(), db.CompressionDB(), db.CompressionRelationsDB()

    def add(user_id, expired):
        file_id = str(uuid.uuid4())
        path = safe_path_test_settings.output_dir / f"{file_id}.jpg"
        path.write_bytes(b"compressed")
        files.insert_file_metadata({
            "id": file_id, "storage_path": str(path), "original_filename": "photo.jpg", "media_type": "jpeg",
            "extension": "jpg", "size_bytes": 10, "sha256_checksum": "0", "user_id": user_id,
        })
        relations.insert_compression_relation({
            "original_file_id": "source", "compressed_file_id": file_id, "original_filename": "photo.jpg",
            "original_media_type": "jpeg", "original_extension": "jpg", "original_size_bytes": 20, "user_id": user_id,
        })
        if expired:
            with files.conn:
                files.conn.execute(
                    f"UPDATE {files.TABLE_NAME} SET created_at = datetime('now', '-2 hours') WHERE id = ?", (file_id,)
                )
        return path

    yield SimpleNamespace(add=add, users=users, files=files, relations=relations)
    for database in (users, files, relations):
        database.close()


def run_cleanup_once():
    stop = MagicMock(spec=threading.Event)
    stop.is_set.return_value = False
    stop.wait.return_value = True
    file_cleanup_task(stop)


def remaining(store):
    ids = [row["id"] for row in store.files.list_files()]
    assert sorted(ids) == sorted(row["compressed_file_id"] for row in store.relations.list_relations())
    return ids


def test_ttl_cleanup_removes_expired_compressed_files(store):
    expired, fresh = store.add(USER, expired=True), store.add(USER, expired=False)
    run_cleanup_once()
    assert (expired.exists(), fresh.exists()) == (False, True)
    assert remaining(store) == [fresh.stem]


def test_ttl_cleanup_keeps_compressed_files_when_disabled(store, monkeypatch):
    path = store.add(USER, expired=True)
    monkeypatch.setattr(db.SettingsDB, "get_admin_cleanup_settings",
                        lambda self: {"cleanup_enabled": False, "cleanup_ttl_minutes": 60})
    run_cleanup_once()
    assert path.exists()


def test_expired_guest_leaves_no_compressed_files(store, monkeypatch):
    monkeypatch.setattr(db.UserDB, "list_expired_guests", lambda self: [{"uuid": USER}])
    guest_file, other_file = store.add(USER, expired=False), store.add(OTHER, expired=False)
    run_cleanup_once()
    assert (guest_file.exists(), other_file.exists()) == (False, True)
    assert remaining(store) == [other_file.stem]


def test_missing_compressed_file_does_not_stop_the_cleanup(store, monkeypatch):
    monkeypatch.setattr(db.UserDB, "list_expired_guests", lambda self: [{"uuid": USER}])
    paths = [store.add(OTHER, expired=True) for _ in range(2)]
    guest_paths = [store.add(USER, expired=False) for _ in range(2)]
    fresh = store.add(OTHER, expired=False)
    # The cleanup reaches the missing file before the one that is still there.
    order = [row["id"] for row in store.files.list_files()]
    for pair in (paths, guest_paths):
        min(pair, key=lambda path: order.index(path.stem)).unlink()
    run_cleanup_once()
    assert [path.exists() for path in (*paths, *guest_paths, fresh)] == [False] * 4 + [True]
    assert remaining(store) == [fresh.stem]


@pytest.mark.parametrize("missing", [False, True])
def test_deleted_user_leaves_no_compressed_files(store, missing):
    store.users.insert_user({
        "uuid": USER, "username": "a", "email": None, "full_name": None,
        "hashed_password": "x", "role": "member", "disabled": False,
    })
    user_file, other_file = store.add(USER, expired=False), store.add(OTHER, expired=False)
    if missing:
        user_file.unlink()
    app = FastAPI()
    app.include_router(users_routes.router)
    app.dependency_overrides[deps.get_current_admin_user] = lambda: {"uuid": "admin"}
    # The routes cache their database objects, so give this app its own.
    for provider, database in (
        (deps.get_user_db, db.UserDB), (deps.get_api_key_db, db.ApiKeyDB), (deps.get_file_db, db.FileDB),
        (deps.get_conversion_db, db.ConversionDB), (deps.get_conversion_relations_db, db.ConversionRelationsDB),
        (deps.get_compression_db, db.CompressionDB), (deps.get_compression_relations_db, db.CompressionRelationsDB),
        (deps.get_settings_db, db.SettingsDB), (deps.get_default_formats_db, db.DefaultFormatsDB),
        (deps.get_user_identity_db, db.UserIdentityDB),
    ):
        app.dependency_overrides[provider] = database
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.delete(f"/users/{USER}").status_code == 200
    assert (user_file.exists(), other_file.exists()) == (False, True)
    assert remaining(store) == [other_file.stem]
