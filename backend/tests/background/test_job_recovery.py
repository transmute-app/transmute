from uuid import uuid4

import pytest

from background import recover_compression_jobs, recover_running_jobs
from core.settings import Settings
from db import (
    CompressionDB, CompressionJobDB, CompressionRelationsDB,
    ConversionDB, ConversionJobDB, ConversionRelationsDB, FileDB, SettingsDB,
)
from db.history import list_history


@pytest.mark.parametrize("job_cls,output_cls,relation_cls,recover", [
    (ConversionJobDB, ConversionDB, ConversionRelationsDB, recover_running_jobs),
    (CompressionJobDB, CompressionDB, CompressionRelationsDB, recover_compression_jobs),
])
@pytest.mark.parametrize("stage", [
    "reserved", "renamed", "metadata", "published", "source_unlinked", "missing", "truncated",
    "other_owner", "other_source_owner", "other_queue", "wrong_path",
])
@pytest.mark.parametrize("keep", [True, False])
def test_recover_reserved_output(tmp_path, monkeypatch, job_cls, output_cls, relation_cls, recover, stage, keep):
    config = Settings(data_dir=tmp_path, _env_file=None)
    for cls in (job_cls, ConversionDB, CompressionDB, relation_cls, FileDB, SettingsDB):
        monkeypatch.setattr(cls, "DB_PATH", config.db_path)
        monkeypatch.setattr(cls, "settings", config)
    jobs, outputs, relations = job_cls(), output_cls(), relation_cls()
    files, preferences = FileDB(), SettingsDB()
    preferences.update_settings("owner", {"keep_originals": keep})
    source_id, output_id = str(uuid4()), str(uuid4())
    source = config.upload_dir / f"{source_id}.png"
    path = config.output_dir / f"{output_id}.png"
    unrelated = config.output_dir / f"{output_id}.png.backup"
    unrelated.write_bytes(b"unrelated")
    metadata = dict(original_filename="source.png", media_type="png", extension=".png",
                    size_bytes=4, sha256_checksum="checksum", user_id="owner")
    if stage != "published":
        if stage != "source_unlinked":
            source.write_bytes(b"test")
        files.insert_file_metadata(dict(metadata, id=source_id, storage_path=str(source),
                                        user_id="other" if stage == "other_source_owner" else "owner"))
    jobs.insert_job({
        "id": "job", "source_file_id": source_id, "user_id": "owner", "output_format": "png",
        "source_filename": "source.png", "source_media_type": "png",
        "source_extension": ".png", "source_size_bytes": 4,
    })
    attempt = jobs.claim_next_queued_job()["attempt_id"]
    assert jobs.reserve_output("job", attempt, output_id)
    if stage not in ("reserved", "missing"):
        path.write_bytes(b"bad" if stage == "truncated" else b"done")
    if stage not in ("reserved", "renamed"):
        output = dict(metadata, id=output_id, storage_path=str(source if stage == "wrong_path" else path),
                      user_id="other" if stage == "other_owner" else "owner")
        if stage == "other_queue":
            other = ConversionDB() if job_cls is CompressionJobDB else CompressionDB()
            other.insert_file_metadata(output)
            other.close()
        else:
            outputs.insert_file_metadata(output)
    if stage in ("published", "source_unlinked", "missing", "truncated"):
        relation = dict(original_file_id=source_id, original_filename="source.png", original_media_type="png",
                        original_extension=".png", original_size_bytes=4, user_id="owner")
        if job_cls is CompressionJobDB:
            relations.insert_compression_relation(dict(relation, compressed_file_id=output_id))
        else:
            relations.insert_conversion_relation(dict(relation, converted_file_id=output_id))

    completed = stage in ("metadata", "published", "source_unlinked", "other_source_owner")
    assert recover() == (0 if completed else 1)
    assert recover() == 0
    job = jobs.get_job("job")
    assert job["attempt_id"] is None
    assert job["output_file_id"] == (output_id if completed else None)
    assert job["status"] == ("completed" if completed else "failed")
    rows, total, active = list_history(jobs, outputs, relations, "owner", 1, 20, "date", "desc")
    assert total == 1 and not active
    assert rows[0]["id"] == (output_id if completed else "job")
    assert rows[0]["source_filename"] == "source.png"
    removed = completed and not keep and stage != "other_source_owner"
    assert source.exists() == (not removed and stage not in ("published", "source_unlinked"))
    assert (files.get_file_metadata(source_id) is None) == (removed or stage == "published")
    assert unrelated.read_bytes() == b"unrelated"
    if stage == "renamed":
        assert not path.exists()
    if completed or stage in ("other_owner", "other_queue"):
        assert path.read_bytes() == b"done"
    for db in (jobs, outputs, relations, files, preferences):
        db.close()


@pytest.mark.parametrize("media,extension", [("png", "zip"), ("pdf/a", "pdf"), ("kepub", "kepub.epub")])
def test_cleanup_uses_published_extension(tmp_path, media, extension):
    from db.job_transitions import _remove_untracked_output

    reserved = str(uuid4())
    orphan = tmp_path / f"{reserved}.{extension}"
    unrelated = tmp_path / f"{uuid4()}.{extension}"
    orphan.touch()
    unrelated.touch()
    _remove_untracked_output(tmp_path, reserved, media, compress=False)
    assert not orphan.exists()
    assert unrelated.exists()
