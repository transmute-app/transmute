from io import BytesIO
from zipfile import ZipFile

import pytest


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
    # Use a substantial image encode so even a worker that claims the job
    # immediately is still cancellable before it starts publishing.
    source = api.upload("png.png")
    path = api.convert(source, "qoi")
    api.request("POST", f"{path}/cancel")
    api.wait(path, "cancelled")
    retried = api.request("POST", f"{path}/retry").json()
    assert retried["id"] == path.split("/")[-1]
    api.download(api.wait(path), "qoi")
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
