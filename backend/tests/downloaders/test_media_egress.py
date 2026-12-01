import asyncio
import subprocess

import pytest

from downloaders import DownloadError, HttpDownloader, YtDlpDownloader
from downloaders import media_worker
from downloaders.media_egress import sandbox_command


def test_private_submission_rejected_before_worker_start(monkeypatch, tmp_path):
    async def unexpected_worker(*args):
        pytest.fail("A blocked submission started the worker")

    monkeypatch.setattr("downloaders.ytdlp_downloader.extract_media", unexpected_worker)
    with pytest.raises(DownloadError, match="non-public address"):
        asyncio.run(YtDlpDownloader().download("http://[::1]/clip.mp4", tmp_path, "clip"))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("case", ["public", "redirect", "media", "rebind", "mixed"])
def test_confined_worker_download(monkeypatch, tmp_path, case):
    # Only a fixture transport is reachable. Each dial must use a numeric
    # public address even when DNS changes between requests.
    public_ip = "93.184.216.34"
    host = "media.example"
    dns = []
    dials = []
    requests = []

    async def resolve(self, hostname, port):
        dns.append(hostname)
        if hostname == "blocked.example" or (case == "rebind" and len(dns) > 1):
            return {"127.0.0.1"}
        if case == "mixed":
            return {public_ip, "::1"}
        assert hostname == host
        return {public_ip}

    async def serve(reader, writer):
        try:
            requests.append(await reader.readuntil(b"\r\n\r\n"))
            if case == "redirect":
                writer.write(b"HTTP/1.1 302 Found\r\nLocation: http://blocked.example/media\r\n"
                             b"Content-Length: 0\r\nConnection: close\r\n\r\n")
            elif case == "media":
                body = b'<html><body><video src="http://blocked.example/media.mp4"></video></body></html>'
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
                             + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
            else:
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: video/mp4\r\n"
                             b"Content-Length: 4\r\nConnection: close\r\n\r\nclip")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def run():
        loop = asyncio.get_running_loop()
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        fixture_address = server.sockets[0].getsockname()
        dial = loop.sock_connect

        async def fixture_dial(sock, destination):
            assert destination == (public_ip, 80)
            dials.append(destination)
            await dial(sock, fixture_address)

        monkeypatch.setattr(loop, "sock_connect", fixture_dial)
        monkeypatch.setenv("http_proxy", "http://unused.example:3128")
        monkeypatch.setattr(HttpDownloader, "_resolve_hostname_ips", resolve)
        async with server:
            return await asyncio.wait_for(
                YtDlpDownloader().download(f"http://{host}/clip.mp4", tmp_path, "clip"), 20)

    if case == "public":
        result, = asyncio.run(run())
        assert result.file_path.read_bytes() == b"clip"
        assert requests and all(b"Host: media.example\r\n" in req for req in requests)
    else:
        with pytest.raises(DownloadError, match="non-public address"):
            asyncio.run(run())
        assert not list(tmp_path.iterdir())
        if case in {"media", "redirect"}:
            assert dns[-1] == "blocked.example"
            assert len(dials) == 1
        else:
            assert not dials


def test_sandbox_applies_to_external_helpers():
    # Probe only the OS permission result. Port zero has no listening service.
    helper = """
import errno, socket
try:
    with socket.socket() as s:
        result = s.connect_ex(("127.0.0.1", 0))
except OSError as exc:
    result = exc.errno
assert result in (errno.EPERM, errno.EACCES), result
"""
    worker = """
import runpy, subprocess, sys
runpy.run_path(sys.argv[1])["restrict_network"]()
subprocess.run([sys.executable, "-I", "-c", sys.argv[2]], check=True)
"""
    subprocess.run([*sandbox_command(), "-c", worker, media_worker.__file__, helper],
                   check=True, timeout=10)
