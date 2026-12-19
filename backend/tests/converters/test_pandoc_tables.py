from pathlib import Path

import pypandoc
import pytest
from docx import Document
from docx.shared import Inches
from lxml import html

from converters import PandasConverter, PandocTableConverter, PyPandocConverter, SpreadsheetPDFConverter
from registry import registry


SAMPLES = Path(__file__).resolve().parents[3] / "assets" / "samples"
TARGETS = {"md", "docx", "odt", "epub", "rst", "tex"}
requires_readers = pytest.mark.skipif(
    not PandocTableConverter.can_register(), reason="needs Pandoc CSV and TSV readers"
)


@pytest.mark.parametrize("fmt", ["csv", "tsv"])
def test_table_routes(tmp_path, fmt):
    assert PandocTableConverter.get_formats_compatible_with(fmt.upper()) == TARGETS
    for target in TARGETS:
        assert PandocTableConverter("input", str(tmp_path), fmt, target).can_convert()
    for target in ("pdf", "html", "txt", "pptx", "rtf"):
        assert not PandocTableConverter("input", str(tmp_path), fmt, target).can_convert()
    assert not PandocTableConverter.get_formats_compatible_with("xlsx")
    assert registry.get_converter_for_conversion(fmt, "pptx") is None
    assert registry.get_converter_for_conversion(fmt, "txt") is None
    for target in ("html", "json", "xlsx"):
        assert registry.get_converter_for_conversion(fmt, target) is PandasConverter
    if registry.get_converter("SpreadsheetPDFConverter"):
        assert registry.get_converter_for_conversion(fmt, "pdf") is SpreadsheetPDFConverter
    assert registry.get_converter_for_conversion("md", "docx") is PyPandocConverter


def test_registration_requires_both_readers(monkeypatch):
    monkeypatch.setattr(pypandoc, "get_pandoc_formats", lambda: (["csv"], ["gfm"]))
    assert not PandocTableConverter.can_register()


@requires_readers
@pytest.mark.parametrize("fmt", ["csv", "tsv"])
@pytest.mark.parametrize("target", sorted(TARGETS))
def test_quoted_table_contents(tmp_path, fmt, target):
    source = SAMPLES / f"table-quoted.{fmt}"
    assert target in registry.get_compatible_formats_and_qualities(fmt)
    converter = registry.get_converter_for_conversion(fmt, target)
    assert converter is PandocTableConverter
    [result] = converter(str(source), str(tmp_path), fmt, target).convert()
    assert Path(result) == tmp_path / f"table-quoted.{target}"
    city = "Zürich, CH" if fmt == "csv" else "Zürich CH"

    if target == "tex":
        # The LaTeX reader drops the writer's multiline cell boxes on reimport.
        tex = Path(result).read_text(encoding="utf-8")
        assert r"\begin{longtable}" in tex
        assert "City & Notes & Code & Units" in tex
        row = next(line for line in tex.splitlines() if city in line)
        assert "first" in row and "second" in row and "& & 17" in row
        assert "Montréal & In stock & A42 & 8" in tex
        return

    reader = "gfm" if target == "md" else target
    markup = pypandoc.convert_file(result, "html", format=reader, extra_args=["--sandbox"])
    table = html.fromstring(markup)
    rows = [
        [" ".join(" ".join(cell.itertext()).split()) for cell in row.xpath("./th|./td")]
        for row in table.xpath("//table//tr")
    ]
    assert rows == [
        ["City", "Notes", "Code", "Units"],
        [city, "first second", "", "17"],
        ["Montréal", "In stock", "A42", "8"],
    ]


@requires_readers
def test_wide_docx_fits_names_and_keeps_first_record_as_data(tmp_path):
    source = tmp_path / "passengers.tsv"
    with (SAMPLES / "tsv.tsv").open(encoding="utf-8") as sample:
        source.write_text("".join(next(sample) for _ in range(12)), encoding="utf-8")
    [result] = PandocTableConverter(str(source), str(tmp_path), "tsv", "docx").convert()
    doc = Document(result)
    page = doc.sections[0]
    table = doc.tables[0]
    assert page.page_width > page.page_height
    assert not table.autofit
    widths = [column.width for column in table.columns]
    available = page.page_width - page.left_margin - page.right_margin
    assert sum(widths) == pytest.approx(available, abs=Inches(0.01))
    assert widths[3] > Inches(2.5)
    assert widths[8] > widths[0]
    assert len(table.rows) == 12
    assert table.cell(0, 3).text == "Braund, Mr. Owen Harris"
    assert not table.rows[0]._tr.xpath("./w:trPr/w:tblHeader")
    assert [cell.width for cell in table.rows[1].cells] == widths


@requires_readers
def test_narrow_docx_keeps_portrait_and_repeating_labels(tmp_path):
    source = SAMPLES / "table-quoted.csv"
    [result] = PandocTableConverter(str(source), str(tmp_path), "csv", "docx").convert()
    doc = Document(result)
    page = doc.sections[0]
    assert page.page_width < page.page_height
    assert doc.tables[0].rows[0]._tr.xpath("./w:trPr/w:tblHeader")


@requires_readers
@pytest.mark.parametrize("fmt,delimiter", [("csv", ","), ("tsv", "\t")])
def test_plain_markdown_table(tmp_path, fmt, delimiter):
    source = tmp_path / f"prices.{fmt}"
    source.write_text(f"Code{delimiter}Cost\n001{delimiter}2.50\n", encoding="utf-8")
    [result] = PandocTableConverter(str(source), str(tmp_path), fmt, "md").convert()
    lines = Path(result).read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("|") and "Code" in lines[0]
    assert [cell.strip() for cell in lines[2].split("|")[1:-1]] == ["001", "2.50"]


@pytest.mark.parametrize("fmt", ["csv", "tsv"])
def test_empty_table(tmp_path, fmt):
    source = tmp_path / f"blank.{fmt}"
    source.write_text("  \n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="table is empty"):
        PandocTableConverter(str(source), str(tmp_path), fmt, "docx").convert()
    assert not source.with_suffix(".docx").exists()
