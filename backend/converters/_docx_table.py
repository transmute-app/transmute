"""Fit a Pandoc-generated delimited table to a Word page."""

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from docx.table import Table

from ._table_layout import TableLayout


def _format_first_row(table: Table, has_header: bool) -> None:
    first = table.rows[0]
    if not has_header:
        for header in first._tr.xpath('./w:trPr/w:tblHeader'):
            header.getparent().remove(header)
        for look in table._tbl.tblPr.xpath('./w:tblLook'):
            look.set(qn('w:firstRow'), '0')
            look.set(qn('w:val'), '0000')
    else:
        for cell in first.cells:
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.bold = True


def fit_docx_table(path: str) -> None:
    doc = Document(path)
    table = doc.tables[0]
    layout = TableLayout.measure([cell.text for cell in row.cells] for row in table.rows)
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.left_margin = section.right_margin = Inches(0.5)
    section.top_margin = section.bottom_margin = Inches(0.5)
    if layout.landscape:
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width, section.page_height = section.page_height, section.page_width

    available = section.page_width - section.left_margin - section.right_margin
    total = sum(layout.widths)
    sizes = [round(available * width / total) for width in layout.widths]
    table.autofit = False
    doc.styles['Compact'].font.size = Pt(10)
    _format_first_row(table, layout.has_header)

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
