import pytest


def test_chunked_upload_then_convert(api, png_bytes):
    payload = {"filename": "chunks.png", "total_size": len(png_bytes), "total_chunks": 2}
    upload_id = api.request("POST", "files/upload/init", json=payload).json()["upload_id"]
    # Send in reverse order to verify assembly follows indices.
    split = len(png_bytes) // 2
    for index, data in [(1, png_bytes[split:]), (0, png_bytes[:split])]:
        params = {"upload_id": upload_id, "chunk_index": index}
        api.request("POST", "files/upload/chunk", params=params, content=data)

    complete = {"upload_id": upload_id}
    source = api.request("POST", "files/upload/complete", json=complete).json()["metadata"]
    api.request("POST", "files/upload/complete", json=complete, expected=404)
    assert api.request("GET", f"files/{source['id']}").content == png_bytes
    api.download(api.wait(api.convert(source, "bmp")), "bmp")


@pytest.mark.parametrize("history", ["conversions", "compressions"])
def test_history_survives_source_removal_until_output_is_deleted(api, png_bytes, history):
    api.request("PATCH", "settings", json={"keep_originals": False})
    source = api.upload("discard.png", png_bytes)
    converting = history == "conversions"
    job = api.convert(source, "jpeg") if converting else api.compress(source)
    result = api.wait(job)
    api.request("GET", f"files/{source['id']}", expected=404)
    api.download(result, "jpeg" if converting else "png")

    [record] = api.request("GET", f"{history}/complete").json()[history]
    assert record["id"] == result["output_file_id"]
    assert record["original_file"]["id"] == source["id"]
    api.request("DELETE", f"{history}/{record['id']}")
    api.request("GET", f"files/{record['id']}", expected=404)
    assert api.request("GET", f"{history}/complete").json()[history] == []


def test_upload_delete(api, png_bytes):
    source = api.upload("temporary.png", png_bytes)
    path = f"files/{source['id']}"
    assert api.request("GET", path).content == png_bytes
    api.request("DELETE", path)
    api.request("GET", path, expected=404)
    assert api.request("GET", "files/ids").json() == []
