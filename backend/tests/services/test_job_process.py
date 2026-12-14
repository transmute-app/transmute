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


@pytest.mark.skipif(sys.platform != "linux", reason="Assimp uses local scratch on Linux")
@pytest.mark.parametrize("reason", ["cancel", "shutdown"])
def test_assimp_scratch_is_reaped_after_forced_stop(settings, monkeypatch, tmp_path, reason):
    local = tmp_path / "local"
    local.mkdir()
    monkeypatch.setattr("services.job_process._LOCAL_TMP", local)
    source = settings.upload_dir / f"{uuid4()}.x"
    source.write_bytes(b"model")
    runner = claim(ConversionJobDB())
    runner.shutdown = Event()
    popen = subprocess.Popen
    # Run the real converter up to the external command. A killed worker
    # cannot run its own TemporaryDirectory cleanup.
    worker = """
import sys, time
from pathlib import Path
from converters import assimp_convert
from job_worker import prepare

def pause_export(work):
    (work / 'output.fbx').write_bytes(b'partial')
    print(work, flush=True)
    time.sleep(15)

assimp_convert._assimp_command = pause_export
prepare(Path(sys.argv[1]), Path(sys.argv[2]))
"""

    def launch(command, **kwargs):
        child = popen(
            [sys.executable, "-c", worker, *command[2:]], cwd=Path(__file__).parents[2],
            stdout=subprocess.PIPE, text=True, **kwargs,
        )
        scratch = Path(child.stdout.readline().strip())
        assert scratch.is_relative_to(local)
        assert (scratch / "input.x").read_bytes() == b"model"
        assert (scratch / "output.fbx").read_bytes() == b"partial"
        if reason == "cancel":
            assert runner.db.cancel_job("job", "owner")
        else:
            runner.shutdown.set()
        return child

    monkeypatch.setattr(subprocess, "Popen", launch)
    with pytest.raises(JobCancelled if reason == "cancel" else JobProcessError):
        runner.run("conversion", "AssimpConverter", {
            "source_metadata": {"media_type": "x", "storage_path": str(source)},
            "user_id": "owner", "output_format": "fbx", "quality": None,
        })
    assert not list(local.iterdir())
    assert not list(settings.tmp_dir.iterdir())
    assert not list(settings.output_dir.iterdir())
    assert source.read_bytes() == b"model"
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


def test_startup_only_removes_local_scratch_with_a_matching_job(settings, monkeypatch, tmp_path):
    local = tmp_path / "local"
    local.mkdir()
    monkeypatch.setattr("services.job_process._LOCAL_TMP", local)
    (settings.tmp_dir / ".transmute-job-local-abandoned").mkdir()
    abandoned = local / "transmute-job-local-abandoned"
    abandoned.mkdir()
    (abandoned / "partial.fbx").write_bytes(b"partial")
    unrelated = local / "transmute-job-local-other"
    unrelated.mkdir()

    cleanup_abandoned_jobs(settings)

    assert list(local.iterdir()) == [unrelated]
    assert not list(settings.tmp_dir.iterdir())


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


@pytest.mark.parametrize("target,handler,extension", [
    ("tgs", "TGSExportConverter", "tgs"),
    ("telegram-webm", "TelegramWebMConverter", "webm"),
])
def test_sticker_job_publishes_real_file_type(settings, target, handler, extension):
    import converters

    if not getattr(converters, handler).can_register():
        pytest.skip("Native sticker dependencies are unavailable")
    path = settings.upload_dir / f"{uuid4()}.png"
    Image.new("RGB", (128, 64), "blue").save(path)
    params = {
        "source_metadata": {"media_type": "png", "storage_path": str(path)},
        "user_id": "owner", "output_format": target, "quality": None,
    }
    runner = claim(ConversionJobDB())
    try:
        result = runner.run("conversion", handler, params)
        assert result["media_type"] == extension
        assert result["extension"] == f".{extension}"
        assert Path(result["storage_path"]).suffix == f".{extension}"
        assert path.exists()
    finally:
        runner.db.close()
