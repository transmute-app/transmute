from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document
import pymupdf
from PIL import Image
import pytest

from converters import docx_batches, pdf2docx_convert
from converters.pdf2docx_convert import PDF2DOCXConverter
from core.settings import Settings


def test_convert_uses_pdf2docx_converter(monkeypatch, safe_path_test_settings):
    input_name = "c" * 32
    input_file = safe_path_test_settings.upload_dir / f"{input_name}.pdf"
    input_file.write_text("pdf fixture")

    output_file = safe_path_test_settings.output_dir / f"{input_name}.docx"
    calls: list[tuple[str, str]] = []
    closed: list[bool] = []

    class FakeConverter:
        fitz_doc = range(1)

        def __init__(self, source_path):
            assert source_path == str(input_file)

        def convert(self, target_path, *, raw_exceptions):
            assert raw_exceptions is True
            calls.append((str(input_file), target_path))
            output_file.write_text("docx output")

        def close(self):
            closed.append(True)

    monkeypatch.setattr(
        PDF2DOCXConverter,
        "_load_pdf_converter_class",
        staticmethod(lambda: FakeConverter),
    )

    converter = PDF2DOCXConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="pdf",
        output_type="docx",
    )

    assert converter.convert() == [str(output_file)]
    assert calls == [(str(input_file), str(output_file))]
    assert closed == [True]


def test_can_register_false_when_dependency_missing(monkeypatch):
    def raise_runtime_error():
        raise RuntimeError("missing dependency")

    monkeypatch.setattr(
        PDF2DOCXConverter,
        "_load_pdf_converter_class",
        staticmethod(raise_runtime_error),
    )

    assert PDF2DOCXConverter.can_register() is False


@pytest.fixture
def batched_converter(tmp_path, monkeypatch):
    monkeypatch.setenv("PDF2DOCX_BATCH_SIZE", "2")
    settings = Settings(data_dir=tmp_path, _env_file=None)
    monkeypatch.setattr(pdf2docx_convert, "get_settings", lambda: settings)
    source = settings.upload_dir / "report.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page(width=400, height=700)  # Blank leading page.
        for i, color in enumerate(("red", "blue", "red", "green"), 2):
            page = pdf.new_page(width=400 if i % 2 else 600, height=700)
            page.insert_text((40, 40), f"Report page {i}")
            image = BytesIO()
            Image.new("RGB", (120, 100), color).save(image, format="PNG")
            page.insert_image(pymupdf.Rect(40, 100, 160, 200), stream=image.getvalue())
        pdf.save(source)
    return PDF2DOCXConverter(str(source), str(settings.output_dir), "pdf", "docx")


def test_batches_preserve_layout_images_and_order(batched_converter, monkeypatch):
    append = docx_batches._append_batch
    get_fonts = pymupdf.Page.get_fonts
    scans = []
    ranges = []

    def count_fonts(page, *args, **kwargs):
        scans.append(page.number)
        return get_fonts(page, *args, **kwargs)

    def record_batch(pdf, document, start, end, fonts, options):
        if start:
            # Images from the previous range are on disk before parsing more pages.
            assert list(Path(batched_converter.output_dir).rglob("image1.png"))
        ranges.append((start, end))
        return append(pdf, document, start, end, fonts, options)

    monkeypatch.setattr(pymupdf.Page, "get_fonts", count_fonts)
    monkeypatch.setattr(docx_batches, "_append_batch", record_batch)
    output, = batched_converter.convert()
    assert ranges == [(0, 2), (2, 4), (4, 5)]
    assert scans == list(range(5))
    doc = Document(output)
    assert [section.page_width.pt for section in doc.sections] == [400, 600, 400, 600, 400]
    assert [p.text for p in doc.paragraphs if p.text] == [f"Report page {n}" for n in range(2, 6)]
    assert len(doc.inline_shapes) == 4
    with ZipFile(output) as package:
        # Both red pictures share the same part, even across batch boundaries.
        assert len([name for name in package.namelist() if name.startswith("word/media/")]) == 3
        assert package.testzip() is None
    assert list(Path(batched_converter.output_dir).iterdir()) == [Path(output)]


def test_failed_batch_cleans_up_and_preserves_original(batched_converter, monkeypatch):
    append = docx_batches._append_batch

    def fail_second_batch(pdf, document, start, end, fonts, options):
        if start:
            raise RuntimeError("batch failed")
        return append(pdf, document, start, end, fonts, options)

    monkeypatch.setattr(docx_batches, "_append_batch", fail_second_batch)
    with pytest.raises(RuntimeError, match="batch failed"):
        batched_converter.convert()
    assert Path(batched_converter.input_file).exists()
    assert not list(Path(batched_converter.output_dir).iterdir())


def test_batch_size_must_be_positive(tmp_path):
    with pytest.raises(ValueError, match="pdf2docx_batch_size"):
        Settings(data_dir=tmp_path, pdf2docx_batch_size=0)
