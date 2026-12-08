"""Private entry point for one yt-dlp job. HTTP requests use connections opened by the parent."""

import json
import socket
import sys
import threading
from contextlib import redirect_stdout


def restrict_network(*, allow_missing_seccomp=False):
    if sys.platform == "linux":
        import errno
        import pyseccomp as seccomp

        # Inherited by every thread and subprocess, including FFmpeg. Permit
        # I/O on connected descriptors passed by the parent, never new sockets.
        policy = seccomp.SyscallFilter(defaction=seccomp.ALLOW)
        for syscall in ("socket", "connect", "io_uring_setup"):
            policy.add_rule(seccomp.ERRNO(errno.EPERM), syscall)
        # Otherwise libseccomp masks kernel errors as ECANCELED.
        try:
            policy.set_attr(seccomp.Attr.API_SYSRAWRC, 1)
        except OSError:
            pass  # Older libseccomp versions lack this diagnostic setting.
        for attempt in range(2):
            try:
                policy.load()
                return
            except OSError as exc:
                if attempt == 0 and seccomp.get_api() > 1:
                    # API level 1 uses prctl to install the same filter.
                    seccomp.set_api(1)
                    continue
                if not allow_missing_seccomp or exc.errno not in (
                    errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP,
                ):
                    raise
                print(
                    "WARNING: ALLOW_MEDIA_IMPORT_WITHOUT_SECCOMP is enabled and the "
                    f"seccomp filter could not be installed ({exc}). The media worker "
                    "and its helpers can open network connections directly.",
                    file=sys.stderr,
                )
                return
    elif sys.platform != "darwin":
        raise RuntimeError("Unsupported network sandbox")
    # On macOS the parent starts this interpreter under sandbox-exec.


def install_transport(channel):
    import yt_dlp
    from yt_dlp.networking import _urllib

    lock = threading.Lock()

    def connect(address, timeout, source_address=None):
        with lock:
            channel.send(json.dumps(address).encode())
            message, fds, _, _ = socket.recv_fds(channel, 2048, 1)
        if not fds:
            raise OSError(message.decode(errors="replace"))
        connection = socket.socket(fileno=fds[0])
        connection.set_inheritable(False)
        connection.settimeout(timeout)
        return connection

    # Change only this disposable interpreter. urllib creates a new connection
    # for each redirect and keeps the real hostname for cookies, Host and TLS.
    _urllib.create_connection = connect

    class DirectRH(_urllib.UrllibRH):
        _SUPPORTED_URL_SCHEMES = ("http", "https", "data")

        def _get_proxies(self, request):
            return {}

    class MediaDL(yt_dlp.YoutubeDL):
        def build_request_director(self, handlers, preferences=None):
            return super().build_request_director([DirectRH])

    return MediaDL


def extract(url, options, downloader_class):
    import yt_dlp

    class Logger:
        last_error = None

        def debug(self, message):
            pass

        def warning(self, message):
            print(message, file=sys.stderr)

        def error(self, message):
            self.last_error = f"Failed to download from supported site: {message}"
            self.warning(message)

    logger = Logger()
    try:
        with downloader_class({**options, "logger": logger}) as downloader:
            info = downloader.extract_info(url, download=True)
            if info is not None:
                entries = info.get("entries") if "entries" in info or info.get("_type") == "playlist" else [info]
                info = {
                    "extractor_key": info.get("extractor_key"),
                    "entries": [{"id": entry.get("id", ""), "title": entry.get("title")}
                                for entry in entries or [] if entry],
                }
    except yt_dlp.utils.DownloadError as exc:
        return {"error": f"Failed to download from supported site: {exc}"}
    return {"info": info, "last_error": logger.last_error}


def main():
    try:
        restrict_network(allow_missing_seccomp=sys.argv[2:] == ["--allow-missing-seccomp"])
    except Exception as exc:
        message = f"Cannot isolate the media import worker: {exc}"
        if sys.platform == "linux":
            message += ". Check that the host kernel and container allow seccomp filters."
        print(message, file=sys.stderr)
        json.dump({"error": message}, sys.stdout)
        return

    try:
        with socket.socket(fileno=int(sys.argv[1])) as channel, redirect_stdout(sys.stderr):
            channel.set_inheritable(False)
            url, options = json.load(sys.stdin)
            result = extract(url, options, install_transport(channel))
    except Exception as exc:
        print(f"Media import worker failed: {exc}", file=sys.stderr)
        sys.exit(1)
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
