import hashlib
from pathlib import Path
import subprocess
import sys
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

from PIL import Image
import pytest

from core.settings import Settings
from db import CompressionJobDB, ConversionJobDB
from services.job_process import (
    JobCancelled, JobProcess, JobProcessError, _kill_group, _kill_windows_tree, cleanup_abandoned_jobs,
)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    config = Settings(data_dir=tmp_path)
    monkeypatch.setattr("services.job_process.get_settings", lambda: config)
    for cls in (CompressionJobDB, ConversionJobDB):
        monkeypatch.setattr(cls, "DB_PATH", config.db_path)
    return config


def claim(db):
    db.insert_job({"id": "job", "source_file_id": "src", "user_id": "owner", "output_format": "png"})
    return JobProcess(db, "job", db.claim_next_queued_job()["attempt_id"])


@pytest.mark.parametrize("db_type,kind,handler,options", [
    (ConversionJobDB, "conversion", "PillowConverter", {"output_format": "png", "quality": None}),
    (CompressionJobDB, "compression", "PillowCompressor", {"compression_level": "light"}),
])
def test_child_produces_verified_output(settings, db_type, kind, handler, options):
    path = settings.upload_dir / f"{uuid4()}.jpg"
    Image.new("RGB", (16, 16), "blue").save(path)
    params = {
        "source_metadata": {"media_type": "jpg", "storage_path": str(path)},
        "user_id": "owner", **options,
    }
    runner = claim(db_type())
    metadata = runner.run(kind, handler, params)
    output = Path(metadata["storage_path"])
    assert output.parent == settings.output_dir
    assert metadata["sha256_checksum"] == hashlib.sha256(output.read_bytes()).hexdigest()
    with Image.open(output) as image:
        assert image.size == (16, 16)
    assert path.exists()
    assert not list(settings.tmp_dir.iterdir())
    assert list(settings.output_dir.iterdir()) == [output]
    runner.db.close()


@pytest.mark.parametrize("reason", ["cancel", "shutdown", "crash"])
def test_interrupted_process_is_reaped_without_publishing(settings, monkeypatch, reason):
    runner = claim(ConversionJobDB())
    runner.shutdown = Event()
    popen = subprocess.Popen
    children = []

    def launch(command, **kwargs):
        if command[0] != sys.executable:
            return popen(command, **kwargs)  # Allow taskkill to run on Windows.
        code = "raise SystemExit(17)" if reason == "crash" else "import time; time.sleep(10)"
        child = popen([sys.executable, "-c", code], **kwargs)
        children.append(child)
        if reason == "cancel":
            assert runner.db.cancel_job("job", "owner")
        elif reason == "shutdown":
            runner.shutdown.set()
        return child

    monkeypatch.setattr(subprocess, "Popen", launch)
    with pytest.raises(JobCancelled if reason == "cancel" else JobProcessError):
        runner.run("conversion", "PillowConverter", {})
    assert children[0].returncode != 0
    assert children[0].returncode is not None
    assert not list(settings.tmp_dir.iterdir())
    assert not list(settings.output_dir.iterdir())
    runner.db.close()


def test_kill_group_stops_worker_and_helper():
    # The helper holds the stdout pipe open until it exits, even if the worker dies.
    helper = "import time; print('ready', flush=True); time.sleep(10)"
    worker = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {helper!r}])"
    with subprocess.Popen(
        [sys.executable, "-c", worker], stdout=subprocess.PIPE, start_new_session=True
    ) as child:
        assert child.stdout.readline().strip() == b"ready"
        _kill_group(child)
        child.communicate(timeout=3)
        assert child.returncode != 0


def test_supervisor_death_stops_worker_and_helper():
    # Both descendants inherit stdout. EOF proves that neither survived the supervisor.
    helper = "import time; print('ready', flush=True); time.sleep(15)"
    worker = (
        "from job_worker import watch_supervisor; import subprocess, sys; watch_supervisor(); "
        f"subprocess.run([sys.executable, '-c', {helper!r}])"
    )
    supervisor = (
        "import subprocess, sys; "
        f"p = subprocess.Popen([sys.executable, '-c', {worker!r}], "
        "stdin=subprocess.PIPE, start_new_session=True); p.wait()"
    )
    with subprocess.Popen(
        [sys.executable, "-c", supervisor], cwd=Path(__file__).parents[2], stdout=subprocess.PIPE
    ) as parent:
        assert parent.stdout.readline().strip() == b"ready"
        parent.kill()
        parent.communicate(timeout=5)


def test_startup_removes_only_worker_directories(settings):
    for root in (settings.tmp_dir, settings.output_dir):
        abandoned = root / ".transmute-job-abandoned"
        abandoned.mkdir()
        (abandoned / "partial.docx").write_bytes(b"partial")
        (root / "other").mkdir()
        (root / "published.docx").write_bytes(b"final")
    cleanup_abandoned_jobs(settings)
    for root in (settings.tmp_dir, settings.output_dir):
        assert sorted(p.name for p in root.iterdir()) == ["other", "published.docx"]


def test_windows_cleanup_targets_worker_tree(monkeypatch, tmp_path):
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    child = Mock(pid=123)
    child.poll.return_value = None
    _kill_windows_tree(child)
    assert run.call_args.args[0] == [
        str(tmp_path / "System32" / "taskkill.exe"), "/PID", "123", "/T", "/F"
    ]
    child.kill.assert_not_called()


@pytest.mark.parametrize("error", [
    FileNotFoundError(),
    subprocess.CalledProcessError(1, "taskkill"),
    subprocess.TimeoutExpired("taskkill", 10),
])
def test_windows_cleanup_falls_back_if_taskkill_fails(monkeypatch, error):
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=error))
    child = Mock(pid=123)
    child.poll.return_value = None
    _kill_windows_tree(child)
    child.kill.assert_called_once_with()


def test_windows_cleanup_skips_exited_worker(monkeypatch):
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    child = Mock(pid=123)
    child.poll.return_value = 17
    _kill_windows_tree(child)
    run.assert_not_called()
    child.kill.assert_not_called()
