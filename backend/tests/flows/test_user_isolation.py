import pytest


@pytest.mark.parametrize("queue", ["jobs", "compression-jobs"])
def test_guest_jobs_and_downloads_are_private(api, other_user, png_bytes, queue):
    source = api.upload("private.png", png_bytes)
    payload = {"id": source["id"]}
    if queue == "jobs":
        payload["output_format"] = "jpeg"
    other_user.request("POST", queue, json=payload, expected=404)

    path = api.convert(source, "jpeg") if queue == "jobs" else api.compress(source)
    result = api.wait(path)
    other_user.request("GET", path, expected=404)
    assert other_user.request("GET", queue).json()["jobs"] == []
    for file_id in [source["id"], result["output_file_id"]]:
        other_user.request("GET", f"files/{file_id}", expected=404)
    api.download(result, "jpeg" if queue == "jobs" else "png")
