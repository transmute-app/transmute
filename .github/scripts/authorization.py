"""Live authorization tests for the disposable app in docker-compose.dast.yml."""

import secrets
from io import BytesIO

import httpx
import pytest
from PIL import Image


@pytest.fixture(scope="module")
def api():
    # Only the internal Compose service. Never send credentials through ZAP.
    with httpx.Client(base_url="http://app:3313/api/", trust_env=False, timeout=15) as client:
        status = client.get("users/bootstrap-status").raise_for_status().json()
        assert status["requires_setup"] is True, "Expected a fresh DAST container"
        yield client


def create_account(api, username, admin=None):
    credentials = {"username": username, "password": secrets.token_urlsafe(24)}
    created = api.post("users", headers=admin, json=credentials)
    assert created.status_code == 201
    login = api.post("users/authenticate", json=credentials).raise_for_status().json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    profile = api.get("users/me", headers=headers).raise_for_status().json()
    assert profile["uuid"] == created.json()["uuid"]
    assert profile["role"] == ("admin" if admin is None else "member")
    return headers


@pytest.fixture(scope="module")
def admin(api):
    return create_account(api, "admin")


@pytest.fixture(scope="module")
def owner(api, admin):
    return create_account(api, "owner", admin)


@pytest.fixture(scope="module")
def member(api, admin):
    return create_account(api, "member", admin)


def test_admin_permissions(api, admin, member):
    account = api.get("users/me", headers=member).raise_for_status().json()
    path = f"users/{account['uuid']}"
    new_user = {"username": "extra", "password": secrets.token_urlsafe(24)}
    anonymous_create = api.post("users", json=new_user)
    assert anonymous_create.status_code == 401
    member_create = api.post("users", headers=member, json=new_user)
    assert member_create.status_code == 403
    assert api.get("users", headers=member).status_code == 403
    promotion = api.patch(path, headers=member, json={"role": "admin"})
    assert promotion.status_code == 403
    assert api.get(path, headers=admin).raise_for_status().json()["role"] == "member"

    users = api.get("users", headers=admin).raise_for_status().json()["users"]
    assert "extra" not in {user["username"] for user in users}
    assert all("hashed_password" not in user for user in users)
    api.patch("settings", headers=admin, json={"cleanup_ttl_minutes": 120}).raise_for_status()
    denied = api.patch("settings", headers=member, json={"cleanup_ttl_minutes": 30})
    assert denied.status_code == 403
    settings = api.get("settings", headers=member).raise_for_status().json()
    assert settings["cleanup_ttl_minutes"] == 120


def test_disabling_account_revokes_existing_access(api, admin, member):
    account = create_account(api, "temporary", admin)
    profile = api.get("users/me", headers=account).raise_for_status().json()
    path = f"users/{profile['uuid']}"
    key = api.post("api-keys", headers=account, json={"name": "CI"}).raise_for_status().json()
    bearer = {"Authorization": f"Bearer {key['raw_key']}"}
    assert api.get("users/me", headers=bearer).status_code == 200

    denied = api.patch(path, headers=member, json={"disabled": True})
    assert denied.status_code == 403
    assert api.get("users/me", headers=account).status_code == 200
    api.patch(path, headers=admin, json={"disabled": True}).raise_for_status()
    assert api.get("users/me", headers=account).status_code == 403
    assert api.get("users/me", headers=bearer).status_code == 401


def test_private_upload(api, owner, member):
    image = BytesIO()
    Image.new("RGB", (2, 2), "green").save(image, "PNG")
    files = {"file": ("sample.png", image.getvalue(), "image/png")}
    upload = api.post("files", headers=owner, files=files).raise_for_status()
    file_id = upload.json()["metadata"]["id"]
    path = f"files/{file_id}"

    assert api.get("files/ids", headers=owner).raise_for_status().json() == [file_id]
    assert api.get("files/ids", headers=member).raise_for_status().json() == []
    assert api.get("files", headers=member).raise_for_status().json()["files"] == []
    assert api.get(path, headers=member).status_code == 404
    assert api.head(path, headers=member).status_code == 404
    batch = {"file_ids": [file_id]}
    batch_download = api.post("files/batch", headers=member, json=batch)
    assert batch_download.status_code == 404
    deletion = api.delete(path, headers=member)
    assert deletion.status_code == 404

    download = api.get(path, headers=owner).raise_for_status()
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.content == image.getvalue()
    api.post("files/batch", headers=owner, json=batch).raise_for_status()
    api.delete(path, headers=owner).raise_for_status()
    assert api.get(path, headers=owner).status_code == 404


def test_private_api_key_and_revocation(api, owner, member):
    key = api.post("api-keys", headers=owner, json={"name": "CI"}).raise_for_status().json()
    path = f"api-keys/{key['id']}"
    listed = api.get("api-keys", headers=owner).raise_for_status().json()["api_keys"]
    assert [item["id"] for item in listed] == [key["id"]]
    assert not {"raw_key", "key_hash"}.intersection(listed[0])
    assert api.get("api-keys", headers=member).raise_for_status().json()["api_keys"] == []
    deletion = api.delete(path, headers=member)
    assert deletion.status_code == 404

    bearer = {"Authorization": f"Bearer {key['raw_key']}"}
    profile = api.get("users/me", headers=bearer).raise_for_status().json()
    assert profile["username"] == "owner"
    assert api.get("users", headers=bearer).status_code == 403
    api.delete(path, headers=owner).raise_for_status()
    assert api.get("users/me", headers=bearer).status_code == 401
