"""Negative checks for the extended suites' output validators."""

from zipfile import ZipFile

import pytest
from PIL import Image, UnidentifiedImageError

from converters.ffmpeg_convert import FFmpegConverter
from tests.extended_outputs import assert_valid_output


def test_mislabeled_image(tmp_path):
    path = tmp_path / "output.png"
    Image.new("RGB", (10, 10)).save(path, format="JPEG")
    with pytest.raises(AssertionError, match="Expected png, got JPEG"):
        assert_valid_output(path, "png")


def test_unreadable_image(tmp_path):
    path = tmp_path / "output.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    with pytest.raises(UnidentifiedImageError):
        assert_valid_output(path, "png")


def test_damaged_archive_member(tmp_path):
    path = tmp_path / "output.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("example.txt", "original")
    path.write_bytes(path.read_bytes().replace(b"original", b"tampered"))
    with pytest.raises(AssertionError, match="Invalid ZIP contents"):
        assert_valid_output(path, "zip")


def test_video_requires_a_video_stream(tmp_path, monkeypatch):
    path = tmp_path / "output.mp4"
    path.write_bytes(b"media")
    probe = {
        "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2"},
        "streams": [
            {"codec_type": "audio", "codec_name": "aac", "sample_rate": "44100"},
            {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
        ],
    }
    monkeypatch.setattr(FFmpegConverter, "_probe_file_media_data", lambda path: probe)
    assert_valid_output(path, "m4a")
    with pytest.raises(AssertionError, match="No recognized video stream"):
        assert_valid_output(path, "mp4")
    with pytest.raises(AssertionError, match="Expected wav"):
        assert_valid_output(path, "wav")
