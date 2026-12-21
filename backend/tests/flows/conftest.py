"""Bootstrap only a fresh app inside the flow-test container."""

import os
import secrets
import time
from io import BytesIO

import httpx
import pytest
from PIL import Image

from .client import FlowClient


def _client():
    return httpx.Client(base_url="http://127.0.0.1:3313/api/", timeout=15, trust_env=False)


@pytest.fixture(scope="session")
def fresh_app():
    if os.environ.get("TRANSMUTE_API_FLOW_TESTS") != "1":
        pytest.skip("API flows require the disposable Docker runtime")
    with _client() as http:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                if http.get("health/ready").status_code == 200:
                    break
            except httpx.ConnectError:
                # The Docker entrypoint starts the display before the HTTP server.
                pass
            time.sleep(0.5)
        else:
            pytest.fail("API did not become ready within 60 seconds")

        status = http.get("users/bootstrap-status").raise_for_status().json()
        assert status["requires_setup"] is True, "Refusing to use an existing installation"
        credentials = {"username": "flow-admin", "password": secrets.token_urlsafe(24)}
        http.post("users", json=credentials).raise_for_status()


def _guest(tmp_path):
    with _client() as http:
        session = http.post("guest/session").raise_for_status().json()
        assert session["user"]["is_guest"]
        http.headers["Authorization"] = f"Bearer {session['access_token']}"
        yield FlowClient(http, tmp_path)
        # Each test owns this guest's entire history. Container teardown also
        # removes unfinished uploads and any jobs still running after failures.
        for resource in ("conversions", "compressions", "files"):
            http.delete(f"{resource}/all").raise_for_status()


@pytest.fixture
def api(fresh_app, tmp_path):
    yield from _guest(tmp_path)


@pytest.fixture
def other_user(fresh_app, tmp_path):
    yield from _guest(tmp_path)


@pytest.fixture
def png_bytes():
    buffer = BytesIO()
    Image.new("RGB", (128, 96), "steelblue").save(buffer, "PNG", compress_level=0)
    return buffer.getvalue()
