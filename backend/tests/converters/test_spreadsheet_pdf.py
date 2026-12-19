from pathlib import Path
import shutil
import uuid

import pymupdf
import pytest
from openpyxl import Workbook

from converters import PandasConverter, SpreadsheetPDFConverter, _libreoffice
from registry import registry


SAMPLES = Path(__file__).resolve().parents[3] / "assets" / "samples"
requires_calc = pytest.mark.skipif(not SpreadsheetPDFConverter.can_register(), reason="needs Calc")


def test_pdf_routes(tmp_path, monkeypatch):
    for fmt in ("XLSX", "xls", "ods", "csv", "tsv"):
        assert SpreadsheetPDFConverter.get_formats_compatible_with(fmt) == {"pdf"}
        assert SpreadsheetPDFConverter("file", str(tmp_path), fmt, "PDF").can_convert()
        assert registry.get_converter_for_conversion(fmt, "json") is PandasConverter

    assert not SpreadsheetPDFConverter.get_formats_compatible_with("json")
    assert not SpreadsheetPDFConverter("file", str(tmp_path), "json", "pdf").can_convert()
    assert not SpreadsheetPDFConverter("file", str(tmp_path), "xls", "png").can_convert()
    assert registry.get_converter_for_conversion("xls", "png") is None
    monkeypatch.setattr(_libreoffice, "soffice_available", lambda: False)
    assert not SpreadsheetPDFConverter.can_register()


def test_writer_only_linux_installation(tmp_path, monkeypatch):
    monkeypatch.setattr(_libreoffice, "soffice_available", lambda: True)
    monkeypatch.setattr(_libreoffice.sys, "platform", "linux")
    monkeypatch.setattr(_libreoffice, "soffice_path", str(tmp_path / "program" / "soffice"))
    assert not SpreadsheetPDFConverter.can_register()


def _print_pdf(settings, sample, contents=None):
    fmt = Path(sample).suffix[1:]
    src = settings.upload_dir / f"{uuid.uuid4().hex}.{fmt}"
    if contents is None:
        shutil.copyfile(SAMPLES / sample, src)
    else:
        src.write_text(contents, encoding="utf-8")

    assert "pdf" in registry.get_compatible_formats_and_qualities(fmt)
    converter = registry.get_converter_for_conversion(fmt, "pdf")
    assert converter is SpreadsheetPDFConverter
    [result] = converter(str(src), str(settings.output_dir), fmt, "pdf").convert()
    assert Path(result) == settings.output_dir / f"{src.stem}.pdf"
    assert list(settings.output_dir.iterdir()) == [Path(result)]
    with pymupdf.open(result) as pdf:
        pages = [page.get_text() for page in pdf]
        assert all(src.stem not in page for page in pages)
        return pages


@requires_calc
def test_visible_sheets_keep_order_and_formula_results(safe_path_test_settings):
    orders, summary = _print_pdf(safe_path_test_settings, "quarterly-orders.xlsx")
    assert "Quarter" in orders and "Total" in orders
    assert "1429" in orders and "1834" in orders
    assert "Autumn" in summary and "793" in summary
    assert "Private notes" not in orders + summary


@requires_calc
def test_custom_print_area_and_scale(safe_path_test_settings):
    settings = safe_path_test_settings
    src = settings.upload_dir / f"{uuid.uuid4().hex}.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Public", "Outside"])
    sheet.print_area = "A1:A1"
    sheet.page_setup.scale = 85
    sheet.page_setup.orientation = "portrait"
    workbook.save(src)

    [result] = SpreadsheetPDFConverter(str(src), str(settings.output_dir), "xlsx", "pdf").convert()
    with pymupdf.open(result) as pdf:
        assert len(pdf) == 1
        assert pdf[0].rect.width < pdf[0].rect.height
        assert "Public" in pdf[0].get_text()
        assert "Outside" not in pdf[0].get_text()


@requires_calc
def test_xls_prints_all_three_sheets(safe_path_test_settings):
    questions, abbreviations, readme = _print_pdf(safe_path_test_settings, "xls.xls")
    assert "What is 2+2?" in questions
    assert "Question Format Abbreviations" in abbreviations
    assert "File Information" in readme


@requires_calc
def test_ods_currency_fits_column(safe_path_test_settings):
    pages = _print_pdf(safe_path_test_settings, "ods.ods")
    assert "$84,219" in pages[0] and "$3,196" in pages[-1]
    assert not any("###" in page for page in pages)


@requires_calc
def test_wide_xlsx_wraps_long_cells(safe_path_test_settings):
    [page] = _print_pdf(safe_path_test_settings, "xlsx.xlsx")
    assert "The best image ever" in " ".join(page.split())
    assert "dontknow" in page


@requires_calc
def test_long_tsv_paginates_vertically(safe_path_test_settings):
    pages = _print_pdf(safe_path_test_settings, "tsv.tsv")
    assert 1 < len(pages) < 30
    assert "Braund, Mr. Owen Harris" in pages[0] and "A/5 21171" in pages[0]
    assert "Dooley, Mr. Patrick" in pages[-1] and "370376" in pages[-1]


@requires_calc
@pytest.mark.parametrize("fmt,sep", [("csv", ","), ("tsv", "\t")])
def test_delimited_text(safe_path_test_settings, fmt, sep):
    data = sep.join(['"Zürich, West"', '0012', '', '=2+3', '"first\nsecond"', '123456789012345678'])
    [page] = _print_pdf(safe_path_test_settings, f"input.{fmt}", data)
    for value in ("Zürich, West", "0012", "=2+3", "first", "second", "123456789012345678"):
        assert value in page
    assert '"' not in page


@requires_calc
def test_empty_input_cannot_return_stale_pdf(safe_path_test_settings):
    settings = safe_path_test_settings
    src = settings.upload_dir / f"{uuid.uuid4().hex}.csv"
    src.touch()
    output = settings.output_dir / f"{src.stem}.pdf"
    output.write_bytes(b"previous")
    converter = SpreadsheetPDFConverter(str(src), str(settings.output_dir), "csv", "pdf")
    assert converter.convert(overwrite=False) == [str(output)]
    with pytest.raises(ValueError, match="no printable content"):
        converter.convert()
    assert output.read_bytes() == b"previous"
    assert list(settings.output_dir.iterdir()) == [output]
