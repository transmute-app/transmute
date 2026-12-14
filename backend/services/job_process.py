"""Supervise one queued attempt without sharing the API's Python interpreter."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import shutil
import signal
import subprocess  # nosec B404
import sys
from tempfile import TemporaryDirectory
from threading import Event

from core import get_settings
from db import CompressionJobDB, ConversionJobDB
from job_worker import kill_windows_tree


_JOB_PREFIX = ".transmute-job-"
_LOCAL_JOB_PREFIX = f"{_JOB_PREFIX}local-"
_LOCAL_TMP = Path("/tmp")  # nosec B108


def _local_scratch(work: Path) -> Path | None:
    # The private job directory doubles as a recovery marker. Its random
    # name identifies exactly one local directory without scanning /tmp.
    if work.name.startswith(_LOCAL_JOB_PREFIX):
        # Use a distinct name even when the configured work root is /tmp.
        return _LOCAL_TMP / work.name.removeprefix(".")
    return None


@contextmanager
def _worker_environment(work: Path):
    """Own the worker's scratch space even when the worker is killed."""
    env = {**os.environ, "TMPDIR": str(work)}
    scratch = _local_scratch(work)
    if scratch is None:
        yield env
        return

    scratch.mkdir(mode=0o700)
    try:
        env["_TRANSMUTE_LOCAL_TMPDIR"] = str(scratch)
        yield env
    finally:
        shutil.rmtree(scratch)


def cleanup_abandoned_jobs(settings) -> None:
    """Run before either queue starts. Leave uploads and published files alone."""
    for root in (settings.tmp_dir, settings.output_dir):
        for path in root.glob(f"{_JOB_PREFIX}*"):
            if path.is_symlink() or not path.is_dir():
                continue
            try:
                scratch = _local_scratch(path) if root == settings.tmp_dir else None
                if scratch is not None and not scratch.is_symlink() and scratch.is_dir():
                    shutil.rmtree(scratch)
                shutil.rmtree(path)
            except OSError:
                logging.getLogger(__name__).warning("Could not clean up %s", path, exc_info=True)


class JobCancelled(Exception):
    """This attempt no longer owns the job."""


class JobProcessError(RuntimeError):
    """The child failed or the server shut down during processing."""


def _kill_windows_tree(child: subprocess.Popen) -> None:
    if child.poll() is not None:
        return
    # Target the live worker by PID and include helpers before the parent exits.
    try:
        kill_windows_tree(child.pid)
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
        # Landlock cannot reliably match files on Docker Desktop bind mounts.
        use_local_tmp = sys.platform == "linux" and handler == "AssimpConverter"
        prefix = _LOCAL_JOB_PREFIX if use_local_tmp else _JOB_PREFIX
        # Keep staging on the output filesystem so publication is a single rename,
        # even when the temporary directory is mounted on a separate volume.
        with (
            TemporaryDirectory(dir=settings.tmp_dir, prefix=prefix) as work,
            TemporaryDirectory(dir=settings.output_dir, prefix=_JOB_PREFIX) as staging,
            _worker_environment(Path(work)) as env,
        ):
            request = Path(work) / "request.json"
            request.write_text(json.dumps(dict(kind=kind, handler=handler, params=params)))
            script = Path(__file__).resolve().parents[1] / "job_worker.py"
            # Only the fixed worker script and parent-created directories are arguments.
            child = subprocess.Popen(  # nosec B603
                [sys.executable, str(script), work, staging],
                stdin=subprocess.PIPE,  # Kept open until exit for the worker's supervisor watch.
                start_new_session=True,
                env=env,
            )
            with child.stdin:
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
