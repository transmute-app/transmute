"""Fit Pandoc's proportional ODT table to the printed page."""

from io import BytesIO
from zipfile import ZipFile

from lxml import etree


def fit_odt_table(path: str, *, landscape: bool) -> None:
    # Only edit the generated document's styles. Preserve member ordering
    # and compression, including the uncompressed mimetype at the start.
    result = BytesIO()
    with ZipFile(path) as source, ZipFile(result, 'w') as target:
        for member in source.infolist():
            contents = source.read(member)
            if member.filename == 'styles.xml':
                contents = _page_styles(contents, landscape)
            target.writestr(member, contents)
    with open(path, 'wb') as output:
        output.write(result.getbuffer())


def _page_styles(contents: bytes, landscape: bool) -> bytes:
    root = etree.fromstring(contents, etree.XMLParser(resolve_entities=False, no_network=True))
    ns = root.nsmap
    style = f"{{{ns['style']}}}"
    fo = f"{{{ns['fo']}}}"
    for page in root.iter(style + 'page-layout-properties'):
        page.set(style + 'print-orientation', 'landscape' if landscape else 'portrait')
        page.set(fo + 'page-width', '11in' if landscape else '8.5in')
        page.set(fo + 'page-height', '8.5in' if landscape else '11in')
        for side in ('left', 'right', 'top', 'bottom'):
            page.set(fo + 'margin-' + side, '0.5in')

    for row in root.iter(style + 'table-row-properties'):
        row.set(fo + 'keep-together', 'always')

    for paragraph in root.findall('.//style:style[@style:name="Table_20_Contents"]', ns):
        spacing = paragraph.find('style:paragraph-properties', ns)
        if spacing is not None:
            spacing.set(fo + 'margin-bottom', '2pt')
        text = paragraph.find('style:text-properties', ns)
        if text is None:
            text = etree.SubElement(paragraph, style + 'text-properties')
        text.set(fo + 'font-size', '10pt')
    return etree.tostring(root, encoding='UTF-8', xml_declaration=True)
