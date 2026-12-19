"""Fit a Pandoc-generated delimited table to a Word page."""

import re
from unicodedata import east_asian_width

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from docx.table import Table


def _column_widths(table: Table) -> list[int]:
    # Budget two character widths for wide glyphs. Cap the contribution of
    # long free-text fields so one outlier cannot squeeze the other columns.
    lengths = [2] * len(table.columns)
    for row in table.rows:
        for index, cell in enumerate(row.cells):
            for line in cell.text.splitlines():
                length = sum(2 if east_asian_width(c) in ('W', 'F') else 1 for c in line[:32])
                lengths[index] = max(lengths[index], min(length, 32))

    # Approximate 10 pt text plus the cell's left and right padding.
    return [12 + 6 * length for length in lengths]


def _format_first_row(table: Table) -> None:
    # Pandoc marks the first record as a repeating header even without labels.
    # Avoid duplicating a primarily numeric record on every page.
    first = table.rows[0]
    cells = first.cells
    numeric = [bool(re.fullmatch(r'[+-]?\d+(?:[.,]\d+)?', cell.text.strip())) for cell in cells]
    if numeric[0] and sum(numeric) > len(cells) / 2:
        for header in first._tr.xpath('./w:trPr/w:tblHeader'):
            header.getparent().remove(header)
        for look in table._tbl.tblPr.xpath('./w:tblLook'):
            look.set(qn('w:firstRow'), '0')
            look.set(qn('w:val'), '0000')
    else:
        for cell in cells:
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.bold = True


def fit_docx_table(path: str) -> None:
    doc = Document(path)
    table = doc.tables[0]
    widths = _column_widths(table)
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.left_margin = section.right_margin = Inches(0.5)
    section.top_margin = section.bottom_margin = Inches(0.5)
    if Pt(sum(widths)) > section.page_width - section.left_margin - section.right_margin:
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width, section.page_height = section.page_height, section.page_width

    available = section.page_width - section.left_margin - section.right_margin
    total = sum(widths)
    sizes = [round(available * width / total) for width in widths]
    table.autofit = False
    doc.styles['Compact'].font.size = Pt(10)
    _format_first_row(table)

    # Readers can use either the table grid or individual cell widths.
    for column, size in zip(table.columns, sizes):
        column.width = size
    for row in table.rows:
        row._tr.get_or_add_trPr().insert_element_before(OxmlElement('w:cantSplit'), 'w:tblHeader')
        for cell, size in zip(row.cells, sizes):
            cell.width = size

    borders = OxmlElement('w:tblBorders')
    line = OxmlElement('w:insideH')
    line.set(qn('w:val'), 'single')
    line.set(qn('w:sz'), '4')
    line.set(qn('w:color'), 'D9D9D9')
    borders.append(line)
    table._tbl.tblPr.insert_element_before(borders, 'w:tblLayout')
    doc.save(path)
