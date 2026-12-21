import asyncio
import hashlib

import httpx
import pytest

from core.settings import Settings
from downloaders import DownloadError
from downloaders.http_downloader import HttpDownloader


class _FakeResponse:
    def __init__(self, url: str, status_code: int, headers: dict[str, str] | None = None, body: bytes = b""):
        self.url = httpx.URL(url)
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body

    async def aiter_bytes(self, chunk_size: int = 1024 * 1024):
        del chunk_size
        if self._body:
            yield self._body


class _FakeStreamContext:
    def __init__(self, response: _FakeResponse):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeAsyncClient:
    def __init__(self, responses: list[_FakeResponse], **kwargs):
        self._responses = responses
        self.kwargs = kwargs
        self.requests: list[str] = []
        self.request_kwargs: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def stream(self, method: str, url: str, **kwargs):
        del method
        self.requests.append(url)
        self.request_kwargs.append(kwargs)
        return _FakeStreamContext(self._responses.pop(0))


@pytest.fixture
def private_downloads(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path, allowed_private_download_cidrs="192.168.1.113/32,10.0.0.0/8,fc00::/7")
    monkeypatch.setattr("downloaders.http_downloader.get_settings", lambda: settings)
    return settings.allowed_private_download_cidrs


@pytest.mark.parametrize("host", ["127.0.0.1", "192.168.1.113", "[fd12::1]"])
def test_validate_url_rejects_non_public_by_default(host):
    with pytest.raises(DownloadError, match="non-public address"):
        asyncio.run(HttpDownloader().validate_url(f"http://{host}/internal.txt"))


@pytest.mark.parametrize("host", [
    "192.168.1.114", "127.0.0.1", "169.254.169.254", "[::1]", "[fd00:ec2::254]",
    "[::ffff:127.0.0.1]", "[2002:0a00:0001::1]", "[fe80::1]", "224.0.0.1",
])
def test_private_downloads_still_reject_other_addresses(private_downloads, host):
    with pytest.raises(DownloadError, match="non-public address"):
        asyncio.run(HttpDownloader().validate_url(f"http://{host}/file", private_cidrs=private_downloads))


@pytest.mark.parametrize("host", ["192.168.1.113", "10.1.2.3", "[fd12::1]", "[::ffff:10.1.2.3]", "93.184.216.34"])
def test_download_allowed_literals(monkeypatch, tmp_path, private_downloads, host):
    url = f"http://{host}:8080/file.txt"
    client = _FakeAsyncClient([_FakeResponse(url, 200, body=b"contents")])
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client)

    result, = asyncio.run(HttpDownloader().download(url, tmp_path, "abc123"))
    assert result.file_path.read_bytes() == b"contents"
    assert client.requests == [url]


def test_download_rejects_mixed_dns_answers(monkeypatch, tmp_path, private_downloads):
    async def resolve(self, hostname, port):
        return {"192.168.1.113", "192.168.1.114", "93.184.216.34"}

    monkeypatch.setattr(HttpDownloader, "_resolve_hostname_ips", resolve)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _FakeAsyncClient([]))
    with pytest.raises(DownloadError, match="non-public address"):
        asyncio.run(HttpDownloader().download("https://nas.test/file.txt", tmp_path, "abc123"))


@pytest.mark.parametrize("target", ["127.0.0.1", "192.168.1.114"])
def test_public_redirect_cannot_reach_blocked_host(monkeypatch, tmp_path, private_downloads, target):
    url = "https://93.184.216.34/start.txt"
    client = _FakeAsyncClient([_FakeResponse(url, 302, headers={"location": f"http://{target}/secret.txt"})])
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client)

    with pytest.raises(DownloadError, match="non-public address"):
        asyncio.run(HttpDownloader().download(url, tmp_path, "abc123"))
    assert client.requests == [url]


def test_download_revalidates_redirect_targets(monkeypatch, tmp_path, private_downloads):
    url = "https://nas.test/start.txt"
    calls = _stub_resolver(monkeypatch, ["192.168.1.113", "127.0.0.1"])
    client = _FakeAsyncClient([_FakeResponse(url, 302, headers={"location": "/secret.txt"})])
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client)

    with pytest.raises(DownloadError, match="non-public address"):
        asyncio.run(HttpDownloader().download(url, tmp_path, "abc123"))

    assert calls["n"] == 2
    assert client.requests == ["https://192.168.1.113/start.txt"]
    assert client.request_kwargs[0]["headers"]["Host"] == "nas.test"
    assert client.request_kwargs[0]["extensions"]["sni_hostname"] == "nas.test"


def test_download_streams_public_response(monkeypatch, tmp_path):
    downloader = HttpDownloader()
    body = b"public file contents"
    responses = [
        _FakeResponse("https://example.com/file.txt", 200, body=body),
    ]

    _stub_resolver(monkeypatch, ["93.184.216.34"])
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _FakeAsyncClient(responses, **kwargs))

    results = asyncio.run(downloader.download("https://example.com/file.txt", tmp_path, "abc123"))

    assert len(results) == 1
    result = results[0]
    assert result.original_filename == "file.txt"
    assert result.size_bytes == len(body)
    assert result.sha256_checksum == hashlib.sha256(body).hexdigest()
    assert result.file_path.read_bytes() == body


# --- DNS rebinding (GHSA-8mfq-273g-2cr7) ---------------------------------


def _stub_resolver(monkeypatch, answers: list[str]):
    """Hand out one DNS answer per lookup so rebinding can be simulated."""
    calls = {"n": 0}

    async def fake_resolve(self, hostname: str, port: int | None) -> set[str]:
        del self, hostname, port
        answer = answers[min(calls["n"], len(answers) - 1)]
        calls["n"] += 1
        return {answer}

    monkeypatch.setattr(HttpDownloader, "_resolve_hostname_ips", fake_resolve)
    return calls


def test_download_connects_to_the_validated_address(monkeypatch, tmp_path):
    """The hostname must never be re-resolved after it passes validation."""
    downloader = HttpDownloader()
    body = b"public file contents"
    responses = [_FakeResponse("https://example.com/file.txt", 200, body=body)]

    # A rebinding nameserver: public on the first lookup, loopback after.
    calls = _stub_resolver(monkeypatch, ["93.184.216.34", "127.0.0.1"])

    client_box = {}

    def _make_client(**kwargs):
        client_box["client"] = _FakeAsyncClient(responses, **kwargs)
        return client_box["client"]

    monkeypatch.setattr(httpx, "AsyncClient", _make_client)

    asyncio.run(downloader.download("https://example.com/file.txt", tmp_path, "abc123"))

    # Exactly one resolution, and the connection targets its result.
    assert calls["n"] == 1
    assert client_box["client"].requests == ["https://93.184.216.34/file.txt"]

    sent = client_box["client"].request_kwargs[0]
    assert sent["headers"]["Host"] == "example.com"
    assert sent["extensions"]["sni_hostname"] == "example.com"


def test_download_rejects_host_resolving_to_loopback(monkeypatch, tmp_path):
    downloader = HttpDownloader()
    _stub_resolver(monkeypatch, ["127.0.0.1"])
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _FakeAsyncClient([], **kwargs))

    with pytest.raises(DownloadError, match="non-public address"):
        asyncio.run(downloader.download("http://rebind.attacker.test/secret", tmp_path, "abc123"))


def test_pinning_preserves_port_and_brackets_ipv6():
    connect_url, extra = HttpDownloader._pin_to_address(
        "https://example.com:8443/a/b?q=1", "2606:4700::1111"
    )

    assert connect_url == "https://[2606:4700::1111]:8443/a/b?q=1"
    # Host must carry the port so the origin routes the request correctly.
    assert extra["headers"]["Host"] == "example.com:8443"
    assert extra["extensions"]["sni_hostname"] == "example.com"


def test_redirect_target_is_resolved_against_the_logical_url(monkeypatch, tmp_path):
    """A relative redirect must join the hostname URL, not the pinned IP."""
    downloader = HttpDownloader()
    validated: list[str] = []
    body = b"redirected body"

    async def fake_validate(self, url: str, *, private_cidrs) -> str:
        del self
        validated.append(url)
        return "93.184.216.34"

    responses = [
        _FakeResponse("https://93.184.216.34/a/start.txt", 302, headers={"location": "/b/final.txt"}),
        _FakeResponse("https://93.184.216.34/b/final.txt", 200, body=body),
    ]

    monkeypatch.setattr(HttpDownloader, "validate_url", fake_validate)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _FakeAsyncClient(responses, **kwargs))

    asyncio.run(downloader.download("https://example.com/a/start.txt", tmp_path, "abc123"))

    assert validated == [
        "https://example.com/a/start.txt",
        "https://example.com/b/final.txt",
    ]
