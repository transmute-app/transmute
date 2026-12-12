import hashlib
from pathlib import Path
import subprocess
import sys
from threading import Event
from uuid import uuid4

from PIL import Image
import pytest

from core.settings import Settings
from db import CompressionJobDB, ConversionJobDB
from services.job_process import JobCancelled, JobProcess, JobProcessError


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
