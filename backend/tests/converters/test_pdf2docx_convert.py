from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

from docx import Document
import pdf2docx
import pymupdf
from PIL import Image
import pytest

from converters import pdf2docx_convert
from converters.pdf2docx_convert import PDF2DOCXConverter
from core.settings import Settings


@pytest.mark.parametrize("page_count, expected_method", [(1, "convert"), (2, "convert"), (3, "convert_batched")])
def test_convert_selects_method_by_batch_size(monkeypatch, safe_path_test_settings, page_count, expected_method):
    monkeypatch.setattr(pdf2docx_convert, "get_settings", lambda: SimpleNamespace(pdf2docx_batch_size=2))
    input_name = "c" * 32
    input_file = safe_path_test_settings.upload_dir / f"{input_name}.pdf"
    input_file.write_text("pdf fixture")

    output_file = safe_path_test_settings.output_dir / f"{input_name}.docx"
    calls: list[tuple[str, str]] = []
    closed: list[bool] = []

    class FakeConverter:
        fitz_doc = range(page_count)

        def __init__(self, source_path):
            assert source_path == str(input_file)

        def convert(self, target_path, *, raw_exceptions):
            assert raw_exceptions is True
            calls.append(("convert", target_path))
            output_file.write_text("docx output")

        def convert_batched(self, target_path, *, batch_size):
            assert batch_size == 2
            calls.append(("convert_batched", target_path))
            output_file.write_text("docx output")

        def close(self):
            closed.append(True)

    monkeypatch.setattr(pdf2docx, "Converter", FakeConverter)

    converter = PDF2DOCXConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="pdf",
        output_type="docx",
    )

    assert converter.convert() == [str(output_file)]
    assert calls == [(expected_method, str(output_file))]
    assert closed == [True]


def test_can_register_false_when_dependency_missing(monkeypatch):
    monkeypatch.delattr(pdf2docx, "Converter")
    assert PDF2DOCXConverter.can_register() is False


def test_can_register_false_with_original_pdf2docx(monkeypatch):
    monkeypatch.delattr(pdf2docx.Converter, "convert_batched")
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


def test_batches_preserve_layout_images_and_order(batched_converter):
    output, = batched_converter.convert()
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
    render = pdf2docx.Page.make_docx
    output = Path(batched_converter.output_dir) / "report.docx"
    output.write_bytes(b"previous conversion")

    def fail_on_third_page(page, document):
        if page.id == 2:
            raise RuntimeError("batch failed")
        return render(page, document)

    monkeypatch.setattr(pdf2docx.Page, "make_docx", fail_on_third_page)
    with pytest.raises(RuntimeError, match="batch failed"):
        batched_converter.convert()
    assert Path(batched_converter.input_file).exists()
    assert output.read_bytes() == b"previous conversion"
    assert list(output.parent.iterdir()) == [output]


def test_batch_size_must_be_positive(tmp_path):
    with pytest.raises(ValueError, match="pdf2docx_batch_size"):
        Settings(data_dir=tmp_path, pdf2docx_batch_size=0)
