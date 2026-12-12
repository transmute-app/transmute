import pytest

from background import recover_compression_jobs, recover_running_jobs
from db import (
    CompressionDB, CompressionJobDB, CompressionRelationsDB,
    ConversionDB, ConversionJobDB, ConversionRelationsDB,
)
from db.history import list_history


@pytest.mark.parametrize("job_cls,output_cls,relation_cls,recover", [
    (ConversionJobDB, ConversionDB, ConversionRelationsDB, recover_running_jobs),
    (CompressionJobDB, CompressionDB, CompressionRelationsDB, recover_compression_jobs),
])
@pytest.mark.parametrize("stage", ["reserved", "metadata", "published", "missing", "other_owner"])
def test_recover_reserved_output(tmp_path, monkeypatch, job_cls, output_cls, relation_cls, recover, stage):
    for cls in (job_cls, output_cls, relation_cls):
        monkeypatch.setattr(cls, "DB_PATH", tmp_path / "jobs.db")
    jobs, outputs, relations = job_cls(), output_cls(), relation_cls()
    jobs.insert_job({
        "id": "job", "source_file_id": "src", "user_id": "owner", "output_format": "png",
        "source_filename": "source.png", "source_media_type": "png",
        "source_extension": ".png", "source_size_bytes": 100,
    })
    attempt = jobs.claim_next_queued_job()["attempt_id"]
    assert jobs.reserve_output("job", attempt, "out")
    path = tmp_path / "out.png"
    if stage != "reserved":
        if stage != "missing":
            path.write_bytes(b"done")
        outputs.insert_file_metadata({
            "id": "out", "storage_path": str(path), "original_filename": "out.png",
            "media_type": "png", "extension": ".png", "size_bytes": 4,
            "sha256_checksum": "checksum", "user_id": "other" if stage == "other_owner" else "owner",
        })
    if stage == "published":
        # The original has already been removed under keep_originals=false.
        relation = dict(original_file_id="src", original_filename="source.png", original_media_type="png",
                        original_extension=".png", original_size_bytes=100, user_id="owner")
        if job_cls is CompressionJobDB:
            relations.insert_compression_relation(dict(relation, compressed_file_id="out"))
        else:
            relations.insert_conversion_relation(dict(relation, converted_file_id="out"))

    completed = stage in ("metadata", "published")
    assert recover() == (0 if completed else 1)
    assert recover() == 0
    job = jobs.get_job("job")
    assert job["attempt_id"] is None
    assert job["output_file_id"] == ("out" if completed else None)
    assert job["status"] == ("completed" if completed else "failed")
    rows, total, active = list_history(jobs, outputs, relations, "owner", 1, 20, "date", "desc")
    assert total == 1 and not active
    assert rows[0]["id"] == ("out" if completed else "job")
    assert rows[0]["source_filename"] == "source.png"
    for db in (jobs, outputs, relations):
        db.close()
