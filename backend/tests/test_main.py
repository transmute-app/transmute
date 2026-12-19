from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from lxml import html

import main as app_main


class DummySettings:
    def __init__(self, resolved_host, port=3313, has_conflict=False):
        self.port = port
        self._resolved_host = resolved_host
        self._has_conflict = has_conflict

    def resolved_bind_host(self):
        return self._resolved_host

    def has_host_override_conflict(self):
        return self._has_conflict


def test_cleanup_starts_after_both_queues_recover(monkeypatch):
    events = []
    monkeypatch.setattr(app_main, "configure_logging", Mock())
    monkeypatch.setattr(app_main, "cleanup_abandoned_jobs", Mock())
    monkeypatch.setattr(app_main, "recover_running_jobs", lambda: events.append("conversion"))
    monkeypatch.setattr(app_main, "recover_compression_jobs", lambda: events.append("compression"))
    monkeypatch.setattr(app_main, "get_conversion_worker_manager_thread", Mock())
    monkeypatch.setattr(app_main, "get_compression_worker_manager_thread", Mock())
    cleanup = Mock()
    cleanup.return_value.start.side_effect = lambda: events.append("cleanup")
    monkeypatch.setattr(app_main, "get_upload_cleanup_thread", cleanup)

    with TestClient(app_main.create_app(start_cleanup=True)):
        assert events == ["conversion", "compression", "cleanup"]
        shutdown = cleanup.call_args.kwargs["stop_event"]
        assert not shutdown.is_set()
    assert shutdown.is_set()
    cleanup.return_value.join.assert_called_once()


def test_run_api_server_uses_resolved_bind_host(monkeypatch):
    captured = {}

    def fake_run(app, host, port, log_config):
        captured["app"] = app
        captured["host"] = host
        captured["port"] = port
        captured["log_config"] = log_config

    monkeypatch.setattr(app_main.uvicorn, "run", fake_run)
    settings = DummySettings(["::", "0.0.0.0"], port=443)
    app = object()

    app_main.run_api_server(app, settings)

    assert captured["app"] is app
    assert captured["host"] == ["::", "0.0.0.0"]
    assert captured["port"] == 443
    assert isinstance(captured["log_config"], dict)


def test_run_api_server_logs_warning_on_host_override(monkeypatch, caplog):
    monkeypatch.setattr(app_main.uvicorn, "run", lambda *args, **kwargs: None)
    settings = DummySettings(["::", "0.0.0.0"], has_conflict=True)

    with caplog.at_level("WARNING"):
        app_main.run_api_server(object(), settings)

    assert "Both host and hosts are configured" in caplog.text


INDEX_HTML = (
    '<head>\n'
    '    <base href="/" />\n'
    '    <script>window.__BASE_PATH__ = "";</script>\n'
    '    <link rel="manifest" href="site.webmanifest" />\n'
    '</head>\n'
)


def test_render_index_html_noop_at_root():
    out = app_main.render_index_html(INDEX_HTML, "")
    assert '<base href="/" />' in out
    assert 'window.__BASE_PATH__ = ""' in out


def test_render_index_html_injects_subpath():
    out = app_main.render_index_html(INDEX_HTML, "/transmute")
    assert '<base href="/transmute/" />' in out
    assert 'window.__BASE_PATH__ = "/transmute"' in out
    # Relative asset references are left untouched (resolved via <base> tag).
    assert 'href="site.webmanifest"' in out


def test_subpath_stays_inside_the_base_attribute_and_script():
    path = '/a"</script>&b'
    page = html.fromstring(app_main.render_index_html(INDEX_HTML, path))
    assert page.find(".//base").get("href") == f"{path}/"
    assert page.find(".//script").text == r'window.__BASE_PATH__ = "/a\"\u003c/script>&b";'


@pytest.fixture
def web_client(monkeypatch, tmp_path):
    settings = app_main.get_settings()
    monkeypatch.setattr(settings, "web_dir", tmp_path)
    monkeypatch.setattr(settings, "root_path", "/transmute")
    (tmp_path / "assets").mkdir()
    (tmp_path / "icons").mkdir()
    source = Path(__file__).resolve().parents[2] / "frontend" / "index.html"
    (tmp_path / "index.html").write_bytes(source.read_bytes())
    return TestClient(app_main.create_app())


@pytest.mark.parametrize("path", ["/", "/settings", "/index.html", "/api/docs"])
def test_html_policy_and_fresh_nonces(web_client, path):
    url = f"/transmute{path}"
    response = web_client.get(url)
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-store"
    policy = response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in policy
    assert "object-src 'none'" in policy
    assert "unsafe-inline" not in policy and "unsafe-eval" not in policy
    page = html.fromstring(response.text)
    inline = page.xpath("//script[not(@src)] | //style")
    nonce = inline[0].get("nonce")
    assert nonce and all(tag.get("nonce") == nonce for tag in inline)
    assert f"'nonce-{nonce}'" in policy
    second = web_client.get(url)
    assert nonce not in second.headers["content-security-policy"]
    assert nonce not in second.text


def test_docs_pin_redoc_and_respect_subpath(web_client):
    response = web_client.get("/transmute/api/docs")
    page = html.fromstring(response.text)
    assert page.get_element_by_id("docs").get("data-spec") == "/transmute/openapi.json"
    assert page.find(".//link").get("href") == "/transmute/icons/beaker-red-bg.png"
    assert not page.xpath("//link[@rel='stylesheet']")
    (script,) = page.xpath("//script[@src]")
    assert script.get("integrity").startswith("sha384-")
    assert script.get("crossorigin") == "anonymous"
    assert f"'nonce-{script.get('nonce')}'" in response.headers["content-security-policy"]


@pytest.mark.parametrize(("path", "status"), [
    ("/api/health/live", 200),
    ("/api/oidc/config", 200),
    ("/openapi.json", 200),
    ("/api/users/me", 401),
    ("/assets/missing.js", 404),
])
def test_nosniff_on_api_and_error_responses(web_client, path, status):
    response = web_client.get(f"/transmute{path}")
    assert response.status_code == status
    assert response.headers["x-content-type-options"] == "nosniff"


def test_nosniff_preserves_partial_file_responses(web_client, tmp_path):
    (tmp_path / "assets" / "test.css").write_bytes(b"body {}")
    response = web_client.get("/transmute/assets/test.css", headers={"Range": "bytes=0-3"})
    assert response.status_code == 206
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-type"].startswith("text/css")
    assert response.content == b"body"
