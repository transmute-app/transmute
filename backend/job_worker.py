"""Child entry point for one conversion or compression. No queue or API startup."""
import json
import os
from pathlib import Path
import signal
import subprocess  # nosec B404
import sys
from threading import Thread


def kill_windows_tree(pid: int) -> None:
    taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
    subprocess.run(  # nosec B603
        [str(taskkill), "/PID", str(pid), "/T", "/F"],
        check=True, timeout=10, capture_output=True,
    )


def _watch_supervisor(pipe: int) -> None:
    # Only the supervisor holds the write end. Even SIGKILL closes it.
    try:
        os.read(pipe, 1)
        if os.name == "posix":
            os.killpg(os.getpid(), signal.SIGKILL)
        elif os.name == "nt":
            kill_windows_tree(os.getpid())
    finally:
        os._exit(1)  # The supervisor cannot collect a result or stop this worker.


def watch_supervisor() -> None:
    # Keep the lifetime pipe private. Helpers expect stdin to be disconnected.
    pipe = os.dup(0)
    with open(os.devnull, "rb") as devnull:
        os.dup2(devnull.fileno(), 0)
    Thread(target=_watch_supervisor, args=(pipe,), daemon=True).start()


def prepare(work: Path, staging: Path) -> dict:
    os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")
    from core import get_settings

    # These settings are private to this process, including scratch space used
    # internally by compressors. The parent cleans both directories on exit.
    settings = get_settings()
    settings.tmp_dir = work
    settings.output_dir = staging
    request = json.loads((work / "request.json").read_text())
    if request["kind"] == "conversion":
        import converters
        from services.conversion_service import prepare_conversion

        return prepare_conversion(
            converter_type=getattr(converters, request["handler"]), **request["params"]
        )
    if request["kind"] == "compression":
        import compressors
        from services.compression_service import prepare_compression

        return prepare_compression(
            compressor_type=getattr(compressors, request["handler"]), **request["params"]
        )
    raise ValueError("Unknown job type")


if __name__ == "__main__":
    watch_supervisor()
    work, staging = map(Path, sys.argv[1:])
    try:
        result = {"metadata": prepare(work, staging)}
    except Exception as exc:
        result = {"error": str(exc) or type(exc).__name__}
    (work / "result.json").write_text(json.dumps(result))
