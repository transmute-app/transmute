"""Follow advertised formats through the queue and validate downloaded bytes."""

from io import BytesIO
from zipfile import ZipFile

import pymupdf
import pytest
from PIL import Image


@pytest.mark.parametrize(("filename", "target"), [
    ("png-transparent.png", "jpeg"),
    ("wav.wav", "flac"),
    ("mp4.mp4", "mp3"),
    ("zip.zip", "tar.gz"),
])
def test_conversion(api, filename, target):
    source = api.upload(filename)
    result = api.wait(api.convert(source, target))
    assert result["output_format"] == target
    api.download(result, target)


def test_pdf_pages_are_packaged_in_order(api):
    with pymupdf.open() as pdf:
        for width in (72, 144):
            pdf.new_page(width=width, height=72)
        source = api.upload("slides.pdf", pdf.tobytes())

    result = api.wait(api.convert(source, "png"))
    with ZipFile(api.download(result, "zip")) as archive:
        assert archive.namelist() == ["slides-page-001.png", "slides-page-002.png"]
        for ratio, name in enumerate(archive.namelist(), start=1):
            with Image.open(BytesIO(archive.read(name))) as page:
                page.load()
                assert page.format == "PNG" and page.width == page.height * ratio
