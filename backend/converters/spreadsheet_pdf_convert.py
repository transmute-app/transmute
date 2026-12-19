"""Print spreadsheets with LibreOffice Calc."""

import csv
import subprocess  # nosec B404
import tempfile
from pathlib import Path

from lxml import etree

from core import validate_safe_path
from . import _libreoffice
from .converter_interface import ConverterInterface


_DELIMITERS = {"csv": ",", "tsv": "\t"}


def _text_filter(source: Path, delimiter: str) -> str:
    # Calc infers numbers even with special number detection disabled. Mark
    # each column as text (format 2) so IDs, leading zeros and decimals survive.
    with source.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, delimiter=delimiter)
        count = max(map(len, rows), default=0)
    if count > 16_384:
        raise ValueError("The table exceeds Calc's limit of 16,384 columns.")
    columns = "/".join(f"{index}/2" for index in range(1, count + 1))

    # Decimal delimiter and quote codes, UTF-8 (76), first row, column
    # formats, and import options including disabled formulas (field 13).
    return (
        f"Text - txt - csv (StarCalc):{ord(delimiter)},34,76,1,{columns},0,"
        "true,false,true,false,false,0,false"
    )


def _prepare_print_layout(path: str, *, delimited: bool) -> None:
    """Adjust Calc's generated flat ODS copy, leaving the upload untouched."""
    doc = etree.parse(path, etree.XMLParser(resolve_entities=False, no_network=True))
    ns = doc.getroot().nsmap
    style = f"{{{ns['style']}}}"
    fo = f"{{{ns['fo']}}}"
    loext = f"{{{ns['loext']}}}"

    if (
        doc.find(".//table:table-cell[@office:value-type]", ns) is None
        and doc.find(".//draw:frame", ns) is None
        and doc.find(".//table:shapes", ns) is None
    ):
        raise ValueError("The spreadsheet has no printable content.")

    if delimited:
        # Calc uses the upload's internal storage ID as the sheet header.
        for header in doc.iter(style + "header"):
            header.set(style + "display", "false")

    for cell in doc.iter(style + "table-cell-properties"):
        cell.set(fo + "wrap-option", "wrap")

    # Calc auto-sizes delimited files. In workbooks very narrow columns can
    # display currency and dates as ###. Cap long text columns so they wrap
    # instead of shrinking every other column on the page.
    for column in doc.iter(style + "table-column-properties"):
        width = column.get(style + "column-width", "")
        if width.endswith(("in", "cm")):
            inches = float(width[:-2]) / (2.54 if width.endswith("cm") else 1)
            if not delimited and inches < 1:
                column.set(style + "column-width", "1in")
            elif inches > 6:
                column.set(style + "column-width", "6in")

    for layout in doc.iter(style + "page-layout-properties"):
        # Retain explicit workbook scaling. For unscaled sheets use A3
        # landscape and fit only the width, so long sheets still paginate.
        if (
            layout.get(style + "scale-to", "100%") != "100%"
            or style + "scale-to-pages" in layout.attrib
            or loext + "scale-to-X" in layout.attrib
            or loext + "scale-to-Y" in layout.attrib
        ):
            continue
        layout.attrib.pop(style + "scale-to", None)
        layout.set(style + "print-orientation", "landscape")
        layout.set(fo + "page-width", "420mm")
        layout.set(fo + "page-height", "297mm")
        layout.set(loext + "scale-to-X", "1")
        layout.set(loext + "scale-to-Y", "0")

    doc.write(path, encoding="UTF-8", xml_declaration=True)


class SpreadsheetPDFConverter(ConverterInterface):
    supported_input_formats = {"xlsx", "xls", "ods", *_DELIMITERS}
    supported_output_formats = {"pdf"}

    @classmethod
    def can_register(cls) -> bool:
        return _libreoffice.calc_available()

    @classmethod
    def get_formats_compatible_with(cls, format_type: str) -> set[str]:
        if format_type.lower() not in cls.supported_input_formats:
            return set()
        return cls.supported_output_formats.copy()

    def can_convert(self) -> bool:
        return self.output_type in self.get_formats_compatible_with(self.input_type)

    def convert(self, overwrite: bool = True, quality: str | None = None) -> list[str]:
        if not self.can_convert():
            raise ValueError(f"Conversion from {self.input_type} to {self.output_type} is not supported.")

        source = Path(self.input_file)
        output = Path(self.output_dir) / f"{source.stem}.pdf"
        validate_safe_path(source)
        validate_safe_path(output)
        if not source.is_file():
            raise FileNotFoundError(f"Input file not found: {source}")
        if not overwrite and output.exists():
            return [str(output)]

        delimiter = _DELIMITERS.get(self.input_type)
        # Stage the PDF too. A failed export must never return a stale file.
        with tempfile.TemporaryDirectory(dir=self.output_dir) as tmp:
            try:
                sheet = _libreoffice.run_soffice(
                    self.input_file, tmp, "fods",
                    input_filter=_text_filter(source, delimiter) if delimiter else None,
                )
                _prepare_print_layout(sheet, delimited=delimiter is not None)
                pdf = _libreoffice.run_soffice(sheet, tmp, "pdf")
            except (subprocess.SubprocessError, RuntimeError) as exc:
                raise RuntimeError("LibreOffice could not print this spreadsheet.") from exc
            Path(pdf).replace(output)
        return [str(output)]
