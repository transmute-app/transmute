"""Content checks shared by the real-file conversion and compression suites."""

import tarfile
import zipfile
from pathlib import Path

import py7zr
import pymupdf
import pyzstd
from PIL import Image

from converters.ffmpeg_convert import FFmpegConverter


# Pillow and ffprobe identify file families, sometimes under a shared name.
_RASTER_FORMATS = {
    "apng": "PNG", "heic": "HEIF", "jp2": "JPEG2000",
    "pbm": "PPM", "pgm": "PPM", "pnm": "PPM", "pfm": "PPM",
    **{fmt: fmt.upper() for fmt in (
        "png", "jpeg", "bmp", "gif", "webp", "tiff", "avif", "heif", "jxl",
        "ico", "dib", "ppm", "pcx", "qoi", "sgi", "tga", "dds", "icns", "xbm",
    )},
}
_AUDIO = {
    "mp3": "mp3", "mp2": "mp3", "wav": "wav", "flac": "flac", "aac": "aac",
    "ac3": "ac3", "aiff": "aiff", "m4a": "mov", "m4b": "mov", "wma": "asf",
    "oga": "ogg", "ogg": "ogg", "opus": "ogg", "mka": "matroska",
}
_VIDEO = {
    "mp4": "mov", "mov": "mov", "3gp": "mov", "3g2": "mov", "m4v": "mov",
    "f4v": "mov", "mkv": "matroska", "webm": "webm", "telegram-webm": "webm",
    "wmv": "asf", "asf": "asf", "avi": "avi", "mpeg": "mpeg", "flv": "flv",
    "ts": "mpegts", "mts": "mpegts", "m2ts": "mpegts", "ogv": "ogg",
}
_TAR_MODES = {"tar": "r:", "tar.gz": "r:gz", "tar.bz2": "r:bz2", "tar.xz": "r:xz"}


def assert_valid_output(path: Path, fmt: str) -> None:
    """Reopen known formats using their contents, regardless of the filename."""
    assert path.is_file() and path.stat().st_size, f"Missing or empty output: {path}"

    if fmt in _RASTER_FORMATS:
        with Image.open(path) as image:
            assert image.format == _RASTER_FORMATS[fmt], f"Expected {fmt}, got {image.format}"
            image.load()
    elif fmt in _AUDIO or fmt in _VIDEO:
        probe = FFmpegConverter._probe_file_media_data(path)
        assert probe, f"ffprobe could not read {path}"
        container = probe["format"]["format_name"].split(",")
        kind, expected = ("audio", _AUDIO[fmt]) if fmt in _AUDIO else ("video", _VIDEO[fmt])
        assert expected in container, f"Expected {fmt}, got {container}"
        streams = [
            s for s in probe["streams"] if s["codec_type"] == kind
            and not s.get("disposition", {}).get("attached_pic")
        ]
        assert streams and streams[0].get("codec_name"), f"No recognized {kind} stream in {path}"
        if kind == "video":
            assert streams[0]["width"] > 0 and streams[0]["height"] > 0, f"Invalid dimensions in {path}"
        else:
            assert int(streams[0]["sample_rate"]) > 0, f"Invalid sample rate in {path}"
    elif fmt in {"pdf", "pdf/a"}:
        with pymupdf.open(path) as doc:
            assert doc.is_pdf and doc.page_count > 0, f"Expected a PDF with pages: {path}"
            doc.load_page(0)
    elif fmt in {"zip", "cbz", "epub", "kepub", "docx", "xlsx", "pptx", "odt", "ods", "odp"}:
        with zipfile.ZipFile(path) as archive:
            assert archive.namelist() and archive.testzip() is None, f"Invalid ZIP contents: {path}"
    elif fmt in {"7z", "cb7"}:
        with py7zr.SevenZipFile(path) as archive:
            assert archive.getnames() and archive.testzip() is None, f"Invalid 7z contents: {path}"
    elif fmt in _TAR_MODES:
        with tarfile.open(path, _TAR_MODES[fmt]) as archive:
            assert archive.getmembers(), f"Empty TAR: {path}"
    elif fmt == "tar.zst":
        with pyzstd.ZstdFile(path) as stream, tarfile.open(fileobj=stream, mode="r:") as archive:
            assert archive.getmembers(), f"Empty TAR: {path}"
