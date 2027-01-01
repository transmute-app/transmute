"""Exercise OIDC login and explicit account linking with isolated SQLite storage."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.deps import get_api_key_db, get_user_db, get_user_identity_db
from api.routes import oidc, users as users_routes
from core.auth import create_access_token, decode_access_token, get_password_hash_str
from db import UserDB, UserIdentityDB

ISSUER = "https://idp.example.test"
PASSWORD = "local-test-password"


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def env(monkeypatch, tmp_path, signing_key):
    settings = oidc.get_settings()
    monkeypatch.setattr(settings, "oidc_issuer_url", ISSUER)
    monkeypatch.setattr(settings, "oidc_client_id", "transmute")
    monkeypatch.setattr(settings, "oidc_client_secret", "client-secret")
    monkeypatch.setattr(settings, "oidc_auto_create_users", True)
    for db_type in (UserDB, UserIdentityDB):
        monkeypatch.setattr(db_type, "DB_PATH", tmp_path / "test.db")
    users, identities = UserDB(), UserIdentityDB()
    user = users.insert_user({
        "uuid": "local-id", "username": "local", "email": "shared@example.test",
        "full_name": None, "hashed_password": get_password_hash_str(PASSWORD), "role": "admin", "disabled": False,
    })
    app = FastAPI()
    app.include_router(oidc.router, prefix="/api")
    oidc.attach_session_middleware(app)
    app.dependency_overrides[get_user_db] = lambda: users
    app.dependency_overrides[get_user_identity_db] = lambda: identities
    app.dependency_overrides[get_api_key_db] = lambda: None
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    local_token, _ = create_access_token(user["uuid"])
    client.headers["Authorization"] = f"Bearer {local_token}"

    metadata = {"issuer": ISSUER, "authorization_endpoint": ISSUER + "/authorize",
                "jwks": {"keys": [json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key()))]}}
    monkeypatch.setattr(oidc, "_load_metadata", AsyncMock(return_value=metadata))
    monkeypatch.setattr(oidc, "_oauth", None)
    monkeypatch.setattr(oidc, "_pending_codes", {})
    provider = oidc._get_oauth().oidc
    claims = {"iss": ISSUER, "sub": "provider-id", "aud": "transmute", "email": user["email"],
              "email_verified": True, "preferred_username": user["username"]}

    def callback(url, browser=client):
        query = parse_qs(urlsplit(url).query)
        now = int(time.time())
        token = jwt.encode({**claims, "nonce": query["nonce"][0], "iat": now, "exp": now + 300},
                           signing_key, algorithm="RS256")
        monkeypatch.setattr(provider, "fetch_access_token", AsyncMock(return_value={"id_token": token, "access_token": "test"}))
        return browser.get("/api/oidc/callback", params={"code": "provider-code", "state": query["state"][0]})

    def login(browser=client):
        return callback(browser.get("/api/oidc/login").headers["location"], browser)

    def start():
        return client.post("/api/oidc/link/start").json()["url"]

    def confirmation():
        return client.get("/api/oidc/link").json()["pending"]["confirmation"]

    yield SimpleNamespace(client=client, users=users, identities=identities, user=user, claims=claims,
                          settings=settings, callback=callback, login=login, start=start, confirmation=confirmation)
    client.close()
    users.close()
    identities.conn.close()


def session_subject(env, redirect):
    code = parse_qs(urlsplit(redirect.headers["location"]).query)["oidc_code"][0]
    token = env.client.post("/api/oidc/exchange", json={"code": code}).json()["access_token"]
    return decode_access_token(token)["sub"]


@pytest.mark.parametrize("verified", [True, "true", False, "false", None])
def test_profile_email_never_selects_a_local_account(env, verified):
    if verified is None:
        del env.claims["email_verified"]
    else:
        env.claims["email_verified"] = verified
    new_id = session_subject(env, env.login())
    created = env.users.get_user(new_id)
    assert new_id != env.user["uuid"]
    assert created["role"] == "member"
    assert created["username"] != env.user["username"]
    assert created["email"] == (env.user["email"] if verified in (True, "true") else None)
    env.claims["email"] = "changed@example.test"
    assert session_subject(env, env.login()) == new_id
    assert env.users.count_users() == 2


def test_explicit_link_with_provisioning_disabled(env):
    env.settings.oidc_auto_create_users = False
    assert env.login().status_code == 403
    assert env.callback(env.start()).headers["location"] == "/account"
    assert env.identities.get_by_issuer_subject(ISSUER, "provider-id") is None
    confirmation = env.confirmation()
    payload = {"confirmation": confirmation, "current_password": "wrong"}
    assert env.client.post("/api/oidc/link/confirm", json=payload).status_code == 403
    payload["current_password"] = PASSWORD
    assert env.client.post("/api/oidc/link/confirm", json={**payload, "confirmation": "stale"}).status_code == 400
    assert env.client.post("/api/oidc/link/confirm", json=payload).status_code == 200
    assert env.client.post("/api/oidc/link/confirm", json=payload).status_code == 400
    assert env.client.get("/api/oidc/link").json()["linked"]
    assert session_subject(env, env.login()) == env.user["uuid"]
    assert env.users.count_users() == 1


@pytest.fixture(params=["deleted now", "deleted by an older version"])
def deleted_sso_user(request, env):
    """An SSO user that an admin deleted. Older versions left the SSO link behind."""
    env.client.app.include_router(users_routes.router, prefix="/api")
    for name in ("api_key", "file", "conversion", "conversion_relations", "settings", "default_formats"):
        env.client.app.dependency_overrides[getattr(users_routes, f"get_{name}_db")] = lambda: MagicMock()
    user_id = session_subject(env, env.login())
    if request.param == "deleted now":
        assert env.client.delete(f"/api/users/{user_id}").status_code == 200
    else:
        env.users.delete_user(user_id)
    return user_id


def test_deleted_user_gets_a_new_account_at_the_next_sign_in(env, deleted_sso_user):
    response = env.login()
    assert response.status_code == 307, response.text
    new_id = session_subject(env, response)
    assert new_id != deleted_sso_user
    assert env.users.get_user(new_id)["role"] == "member"
    assert env.identities.get_identities_for_user(deleted_sso_user) == []


def test_deleted_user_is_refused_when_provisioning_is_disabled(env, deleted_sso_user):
    env.settings.oidc_auto_create_users = False
    assert env.login().status_code == 403
    assert env.users.count_users() == 1


def test_identity_of_a_deleted_user_can_be_linked_to_another_account(env, deleted_sso_user):
    env.callback(env.start())
    payload = {"confirmation": env.confirmation(), "current_password": PASSWORD}
    response = env.client.post("/api/oidc/link/confirm", json=payload)
    assert response.status_code == 200, response.text
    assert session_subject(env, env.login()) == env.user["uuid"]


def test_failed_user_deletion_keeps_the_sso_link(env, monkeypatch):
    user_id = session_subject(env, env.login())
    monkeypatch.setattr(env.users, "delete_user", MagicMock(side_effect=RuntimeError("injected database failure")))
    with pytest.raises(RuntimeError, match="injected database failure"):
        users_routes.delete_user(
            user_id, db=env.users, current_user=env.user, api_key_db=MagicMock(), file_db=MagicMock(),
            conversion_db=MagicMock(), conversion_relations_db=MagicMock(), compression_db=MagicMock(),
            compression_relations_db=MagicMock(), settings_db=MagicMock(), default_formats_db=MagicMock(),
            identity_db=env.identities,
        )
    assert session_subject(env, env.login()) == user_id


def test_matching_subject_from_a_different_issuer_is_a_separate_account(env):
    previous_issuer = "https://previous-idp.example.test"
    env.identities.link_identity(env.user["uuid"], previous_issuer, env.claims["sub"])
    current_owner = session_subject(env, env.login())
    assert current_owner != env.user["uuid"]
    assert env.identities.get_by_issuer_subject(previous_issuer, env.claims["sub"])["user_uuid"] == env.user["uuid"]
    assert env.identities.get_by_issuer_subject(ISSUER, env.claims["sub"])["user_uuid"] == current_owner


def test_identity_already_owned_by_another_user_stays_there(env):
    owner = session_subject(env, env.login())
    env.callback(env.start())
    payload = {"confirmation": env.confirmation(), "current_password": PASSWORD}
    assert env.client.post("/api/oidc/link/confirm", json=payload).status_code == 409
    assert session_subject(env, env.login()) == owner


def test_confirmation_bound_to_current_local_user(env):
    env.callback(env.start())
    payload = {"confirmation": env.confirmation(), "current_password": PASSWORD}
    other = env.users.insert_user({**env.user, "uuid": "other-id", "username": "other"})
    token, _ = create_access_token(other["uuid"])
    env.client.headers["Authorization"] = f"Bearer {token}"
    assert env.client.get("/api/oidc/link").json()["pending"] is None
    assert env.client.post("/api/oidc/link/confirm", json=payload).status_code == 400
    assert env.identities.get_by_issuer_subject(ISSUER, "provider-id") is None


def test_disabled_user_cannot_finish_link(env):
    env.callback(env.start())
    payload = {"confirmation": env.confirmation(), "current_password": PASSWORD}
    env.users.update_user(env.user["uuid"], {"disabled": True})
    assert env.client.post("/api/oidc/link/confirm", json=payload).status_code == 403
    assert env.identities.get_by_issuer_subject(ISSUER, "provider-id") is None


def test_link_callback_requires_matching_browser_state(env):
    url = env.start()
    env.client.cookies.clear()
    assert env.callback(url).status_code == 400
    assert env.identities.get_by_issuer_subject(ISSUER, "provider-id") is None
    assert env.users.count_users() == 1


def test_guest_and_passwordless_accounts_cannot_start_link(env):
    for marker in ("!guest-no-password", "!oidc-no-password"):
        env.users.update_user(env.user["uuid"], {"hashed_password": marker})
        assert env.client.post("/api/oidc/link/start").status_code == 403
        assert not env.client.get("/api/oidc/link").json()["enabled"]


def test_legacy_link_to_anonymous_guest_is_denied(env):
    guest = env.users.insert_user({
        **env.user, "uuid": "guest-id", "username": "guest", "is_guest": True,
        "role": "guest", "hashed_password": "!guest-no-password",
    })
    env.identities.link_identity(guest["uuid"], ISSUER, env.claims["sub"])
    assert env.login().status_code == 403
    assert env.users.count_users() == 2


def test_expired_confirmation_requires_a_new_provider_sign_in(env, monkeypatch):
    env.callback(env.start())
    payload = {"confirmation": env.confirmation(), "current_password": PASSWORD}
    monkeypatch.setattr(oidc, "time", SimpleNamespace(time=lambda: time.time() + 301))
    assert env.client.post("/api/oidc/link/confirm", json=payload).status_code == 400
    assert env.identities.get_by_issuer_subject(ISSUER, "provider-id") is None


def test_failed_identity_insert_rolls_back_new_user(env, monkeypatch):
    def fail_insert(*args):
        raise RuntimeError("injected database failure")

    monkeypatch.setattr(env.identities, "insert_identity", fail_insert)
    with pytest.raises(RuntimeError, match="injected database failure"):
        env.login()
    assert env.users.count_users() == 1


def test_exchange_is_bound_to_the_browser_and_single_use(env):
    redirect = env.login()
    code = parse_qs(urlsplit(redirect.headers["location"]).query)["oidc_code"][0]
    with TestClient(env.client.app, base_url="https://testserver", follow_redirects=False) as other:
        env.login(other)
        assert other.post("/api/oidc/exchange", json={"code": code}).status_code == 400
    owner = env.identities.get_by_issuer_subject(ISSUER, "provider-id")["user_uuid"]
    assert session_subject(env, redirect) == owner
    assert env.client.post("/api/oidc/exchange", json={"code": code}).status_code == 400


def test_account_switch_supersedes_unredeemed_login(env):
    first = env.login()
    env.claims["sub"] = "second-id"
    second = env.login()
    code = parse_qs(urlsplit(first.headers["location"]).query)["oidc_code"][0]
    assert env.client.post("/api/oidc/exchange", json={"code": code}).status_code == 400
    assert session_subject(env, second) == env.identities.get_by_issuer_subject(ISSUER, "second-id")["user_uuid"]


@pytest.mark.parametrize("subject", [123, "x" * 256])
def test_invalid_subject_is_rejected_before_account_resolution(env, subject):
    env.claims["sub"] = subject
    assert env.login().status_code == 400
    assert env.users.count_users() == 1
    assert env.identities.get_identities_for_user(env.user["uuid"]) == []


def test_discovery_requires_exact_configured_issuer(monkeypatch):
    import asyncio

    monkeypatch.setattr(oidc.get_settings(), "oidc_issuer_url", ISSUER)
    monkeypatch.setattr(oidc, "_metadata_cache", None)
    response = MagicMock()
    response.json.return_value = {"issuer": ISSUER + "/other"}
    transport = AsyncMock()
    transport.__aenter__.return_value.get.return_value = response
    monkeypatch.setattr(oidc.httpx, "AsyncClient", lambda: transport)
    with pytest.raises(HTTPException) as rejected:
        asyncio.run(oidc._load_metadata())
    assert rejected.value.status_code == 502
    assert oidc._metadata_cache is None


def test_two_concurrent_confirmations_can_only_bind_one_owner(env):
    second_user = env.users.insert_user({**env.user, "uuid": "other-id", "username": "other"})
    with TestClient(env.client.app, base_url="https://testserver", follow_redirects=False) as second:
        token, _ = create_access_token(second_user["uuid"])
        second.headers["Authorization"] = f"Bearer {token}"
        browsers = [env.client, second]
        payloads = []
        for browser in browsers:
            url = browser.post("/api/oidc/link/start").json()["url"]
            env.callback(url, browser)
            pending = browser.get("/api/oidc/link").json()["pending"]
            payloads.append({"confirmation": pending["confirmation"], "current_password": PASSWORD})

        ready = Barrier(2)

        def confirm(browser, payload):
            ready.wait(timeout=10)
            return browser.post("/api/oidc/link/confirm", json=payload).status_code

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(confirm, browsers, payloads))
    assert sorted(results) == [200, 409]
    expected_owner = [env.user["uuid"], second_user["uuid"]][results.index(200)]
    assert session_subject(env, env.login()) == expected_owner
