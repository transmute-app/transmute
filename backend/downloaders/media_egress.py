"""Open public TCP connections on behalf of a network-confined yt-dlp worker."""

import asyncio
import json
import os
import signal
import socket
import sys
from contextlib import suppress
from pathlib import Path

from core.settings import get_settings

from .downloader_interface import DownloadError
from .http_downloader import HttpDownloader


async def _serve_connections(channel: socket.socket) -> None:
    loop = asyncio.get_running_loop()
    guard = HttpDownloader()
    while True:
        message = await loop.sock_recv(channel, 4096)
        try:
            host, port = json.loads(message)
            if not isinstance(host, str) or type(port) is not int or not 0 < port <= 65535:
                raise ValueError("Invalid destination")
            addresses = await guard.resolve_public_addresses(host, port)
            for address in addresses:
                family = socket.AF_INET6 if ":" in address else socket.AF_INET
                with socket.socket(family, socket.SOCK_STREAM) as connection:
                    connection.setblocking(False)
                    # Numeric dial, logical hostname for TLS and Host in the worker.
                    try:
                        await asyncio.wait_for(loop.sock_connect(connection, (address, port)), 60)
                    except OSError:
                        if address == addresses[-1]:
                            raise
                        continue
                    socket.send_fds(channel, [b"ok"], [connection.fileno()])
                    break
        except (DownloadError, OSError, ValueError, TypeError) as exc:
            await loop.sock_sendall(channel, str(exc).encode()[:2048] or b"Connection failed")


def sandbox_command() -> list[str]:
    command = [sys.executable, "-I"]
    if sys.platform == "darwin":
        command = ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)", *command]
    elif sys.platform != "linux":
        raise DownloadError("Media imports require a supported network sandbox")

    return command


async def extract_media(url: str, options: dict) -> tuple[dict | None, str | None]:
    command = [*sandbox_command(), str(Path(__file__).with_name("media_worker.py"))]
    worker_flags = []
    if sys.platform == "linux" and get_settings().allow_media_import_without_seccomp:
        worker_flags.append("--allow-missing-seccomp")
    parent, child = socket.socketpair(type=socket.SOCK_DGRAM)
    with parent, child:
        parent.setblocking(False)
        try:
            process = await asyncio.create_subprocess_exec(
                *command, str(child.fileno()), *worker_flags, pass_fds=(child.fileno(),),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            raise DownloadError("Cannot start the network sandbox for media imports") from exc
        child.close()
        broker = asyncio.create_task(_serve_connections(parent))
        exchange = asyncio.create_task(process.communicate(json.dumps([url, options]).encode()))
        try:
            done, _ = await asyncio.wait((broker, exchange), return_when=asyncio.FIRST_COMPLETED)
            if broker in done:
                raise DownloadError("Media connection broker stopped") from broker.exception()
            output, _ = exchange.result()
            if process.returncode:
                raise DownloadError("Media import worker failed")
            try:
                result = json.loads(output)
            except ValueError as exc:
                raise DownloadError("Invalid response from media import worker") from exc
            if "error" in result:
                raise DownloadError(result["error"])
            return result["info"], result["last_error"]
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            broker.cancel()
            await asyncio.gather(exchange, broker, return_exceptions=True)
            await process.wait()
