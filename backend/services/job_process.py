"""Supervise one queued attempt without sharing the API's Python interpreter."""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import signal
import subprocess  # nosec B404
import sys
from tempfile import TemporaryDirectory
from threading import Event

from core import get_settings
from db import CompressionJobDB, ConversionJobDB


class JobCancelled(Exception):
    """This attempt no longer owns the job."""


class JobProcessError(RuntimeError):
    """The child failed or the server shut down during processing."""


def _kill_windows_tree(child: subprocess.Popen) -> None:
    if child.poll() is not None:
        return
    # Target the live worker by PID and include helpers before the parent exits.
    taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
    try:
        subprocess.run(  # nosec B603
            [str(taskkill), "/PID", str(child.pid), "/T", "/F"],
            check=True, timeout=10, capture_output=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        if child.poll() is None:
            logging.getLogger(__name__).warning(
                "Could not stop worker %s's process tree, stopping the worker alone: %s", child.pid, exc
            )
            child.kill()


def _kill_group(child: subprocess.Popen) -> None:
    # Converters may have started helpers such as FFmpeg or Ghostscript.
    try:
        if os.name == "posix":
            os.killpg(child.pid, signal.SIGKILL)
        elif os.name == "nt":
            _kill_windows_tree(child)
        else:
            child.kill()
    except ProcessLookupError:
        # The worker and its helpers may have already exited before we sent the signal.
        pass
    child.wait()


@dataclass
class JobProcess:
    db: ConversionJobDB | CompressionJobDB
    job_id: str
    attempt_id: str
    shutdown: Event | None = None

    def _check_active(self) -> None:
        if self.shutdown is not None and self.shutdown.is_set():
            raise JobProcessError("Server stopped during processing. Retry the job to start again.")
        current = self.db.get_job(self.job_id)
        if not current or current["attempt_id"] != self.attempt_id:
            raise JobCancelled

    def run(self, kind: str, handler: str, params: dict) -> dict:
        settings = get_settings()
        self._check_active()
        # Keep staging on the output filesystem so publication is a single rename,
        # even when the temporary directory is mounted on a separate volume.
        with (
            TemporaryDirectory(dir=settings.tmp_dir) as work,
            TemporaryDirectory(dir=settings.output_dir) as staging,
        ):
            request = Path(work) / "request.json"
            request.write_text(json.dumps(dict(kind=kind, handler=handler, params=params)))
            script = Path(__file__).resolve().parents[1] / "job_worker.py"
            # Only the fixed worker script and parent-created directories are arguments.
            child = subprocess.Popen(  # nosec B603
                [sys.executable, str(script), work, staging],
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                env={**os.environ, "TMPDIR": work},
            )
            try:
                while True:
                    try:
                        code = child.wait(timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        self._check_active()
            finally:
                if child.returncode != 0:
                    _kill_group(child)

            if code != 0:
                raise JobProcessError(f"Job process exited unexpectedly (exit code {code}).")
            result_path = Path(work) / "result.json"
            if not result_path.is_file():
                raise JobProcessError("Job process exited without a result.")
            result = json.loads(result_path.read_text())
            if "error" in result:
                raise JobProcessError(result["error"])
            metadata = result["metadata"]
            staged = Path(metadata["storage_path"])
            if staged.resolve().parent != Path(staging).resolve() or staged.is_symlink():
                raise JobProcessError("Invalid staged output path")
            if not self.db.reserve_output(self.job_id, self.attempt_id, metadata["id"]):
                raise JobCancelled
            metadata["storage_path"] = str(staged.rename(settings.output_dir / staged.name))
            return metadata
