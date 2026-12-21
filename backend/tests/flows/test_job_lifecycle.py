import os
import tomllib
from io import BytesIO
from uuid import UUID
from zipfile import ZipFile

import pytest

from core import get_settings


def test_concurrent_batch_download(api, png_bytes):
    source = api.upload("picture.png", png_bytes)
    targets = ["jpeg", "bmp"]
    paths = [api.convert(source, target) for target in targets]
    results = [api.wait(path) for path in paths]
    ids = [job["output_file_id"] for job in results]
    assert len(set(ids)) == len(targets)

    batch = api.request("POST", "files/batch", json={"file_ids": ids})
    with ZipFile(BytesIO(batch.content)) as archive:
        assert set(archive.namelist()) == {"picture.jpeg", "picture.bmp"}
        for job, target in zip(results, targets, strict=True):
            assert archive.read(f"picture.{target}") == api.download(job, target).read_bytes()


def test_cancel_then_retry(api):
    source = api.upload("retry.json", b'{"answer": 42}')
    # The worker and test share only this disposable container's storage.
    # A FIFO with no writer blocks the JSON reader until cancellation kills
    # the attempt. No encoder speed or timing assumption is needed.
    upload = get_settings().upload_dir / f"{UUID(source['id'])}.json"
    saved = upload.rename(upload.with_suffix(".saved"))
    try:
        os.mkfifo(upload, mode=0o600)
        path = api.convert(source, "toml")
        api.wait(path, "running")
        api.request("POST", f"{path}/cancel")
        api.wait(path, "cancelled")
    finally:
        saved.replace(upload)

    retried = api.request("POST", f"{path}/retry").json()
    assert retried["id"] == path.split("/")[-1]
    output = api.download(api.wait(path), "toml")
    assert tomllib.loads(output.read_text()) == {"answer": 42}
    api.request("POST", f"{path}/retry", expected=409)


@pytest.mark.parametrize("queue", ["jobs", "compression-jobs"])
def test_worker_failure_has_no_output(api, queue):
    source = api.upload("broken.png", b"invalid image data")
    path = api.convert(source, "jpeg") if queue == "jobs" else api.compress(source)
    failed = api.wait(path, "failed")
    assert failed["error_message"]
    api.request("DELETE", path, expected=204)
    api.request("GET", path, expected=404)


def test_invalid_target_is_rejected_before_enqueue(api, png_bytes):
    source = api.upload("flat.png", png_bytes)
    api.request("POST", "jobs", json={"id": source["id"], "output_format": "mp3"}, expected=400)
    assert api.request("GET", "jobs").json()["jobs"] == []
