from io import BytesIO

import pymupdf
from PIL import Image

from .client import SAMPLES


def test_png_compression_preserves_pixels(api, png_bytes):
    source = api.upload("flat.png", png_bytes)
    result = api.wait(api.compress(source))
    assert result["compression_level"] == "max"
    output = api.download(result, "png")
    assert output.stat().st_size < len(png_bytes)
    with Image.open(output) as image, Image.open(BytesIO(png_bytes)) as original:
        assert image.size == original.size
        assert image.convert("RGB").tobytes() == original.tobytes()


def test_pdf_compression_preserves_pages(api):
    source = api.upload("pdf-imgheavy.pdf")
    result = api.wait(api.compress(source))
    output = api.download(result, "pdf")
    assert output.stat().st_size < source["size_bytes"]
    with pymupdf.open(output) as pdf, pymupdf.open(SAMPLES / "pdf-imgheavy.pdf") as original:
        assert pdf.page_count == original.page_count
