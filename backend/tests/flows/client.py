"""Small HTTP helpers for the two asynchronous job APIs."""

import time
from pathlib import Path

import httpx
import pytest

from tests.extended_outputs import assert_valid_output


SAMPLES = Path(__file__).resolve().parents[3] / "assets" / "samples"


class FlowClient:
    def __init__(self, http: httpx.Client, tmp_path: Path):
        self.http = http
        self.tmp_path = tmp_path

    def request(self, method: str, path: str, *, expected: int = 200, **kwargs) -> httpx.Response:
        response = self.http.request(method, path, **kwargs)
        if response.status_code != expected:
            pytest.fail(f"{method} {path} returned {response.status_code}, expected {expected}")
        return response

    def upload(self, filename: str, data: bytes | None = None) -> dict:
        if data is None:
            data = (SAMPLES / filename).read_bytes()
        response = self.request("POST", "files", files={"file": (filename, data)})
        source = response.json()["metadata"]
        assert source["original_filename"] == filename and source["size_bytes"] == len(data)
        return source

    def convert(self, source: dict, target: str) -> str:
        assert target in source["compatible_formats"], f"{target} not offered for {source['original_filename']}"
        return self._submit("jobs", source, output_format=target, quality="low")

    def compress(self, source: dict) -> str:
        return self._submit("compression-jobs", source, compression_level="max")

    def _submit(self, queue: str, source: dict, **options) -> str:
        payload = {"id": source["id"], **options}
        job = self.request("POST", queue, expected=201, json=payload).json()
        assert job["source_file_id"] == source["id"]
        return f"{queue}/{job['id']}"

    def wait(self, path: str, expected: str = "completed") -> dict:
        deadline = time.monotonic() + 90
        while True:
            job = self.request("GET", path).json()
            assert job["id"] == path.split("/")[-1]
            status = job["status"]
            if status == expected:
                assert bool(job["output_file_id"]) == (expected == "completed")
                return job
            if status not in {"queued", "running"} or time.monotonic() >= deadline:
                pytest.fail(f"Waiting for {path} to be {expected}, got {status}. {job.get('error_message') or ''}")
            time.sleep(0.25)

    def download(self, result: dict, fmt: str) -> Path:
        output_id = result["output_file_id"]
        assert output_id != result["source_file_id"]
        response = self.request("GET", f"files/{output_id}")
        path = self.tmp_path / f"{output_id}.{fmt}"
        path.write_bytes(response.content)
        assert_valid_output(path, fmt)
        return path
