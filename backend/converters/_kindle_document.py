"""Clean up layout artifacts in Calibre's editable Kindle exports."""

from pathlib import Path

from docx import Document
from docx.oxml.ns import qn


def tidy_text(path: Path) -> None:
    """Keep at most one blank line between paragraphs, preserving indentation."""
    cleaned = path.with_suffix('.tmp')
    with path.open(encoding='utf-8') as source, cleaned.open('w', encoding='utf-8') as out:
        started = pending_blank = False
        for line in source:
            if not line.strip():
                pending_blank = started
                continue
            if pending_blank:
                out.write('\n')
            out.write(line)
            started = True
            pending_blank = False
    if not started:
        raise RuntimeError("This book contains no extractable text.")
    cleaned.replace(path)


def _trim_spacers_before(node) -> None:
    # Only discard plain whitespace paragraphs. An apparently empty paragraph
    # can contain a cover, bookmark, field, section boundary or explicit break.
    while (p := node.getprevious()) is not None and p.tag == qn('w:p'):
        if p.text.strip() or p.xpath(
            './*[not(self::w:pPr or self::w:r)] | '
            './w:pPr/*[not(self::w:pStyle or self::w:pageBreakBefore)] | '
            './w:r/*[not(self::w:t or self::w:rPr)]'
        ):
            break
        p.getparent().remove(p)


def _tidy_contents(body) -> None:
    # The generated contents field inherits the book's body paragraph spacing,
    # which can push a single entry onto an otherwise empty page.
    for entry in body.xpath('./w:p[w:r/w:instrText[starts-with(normalize-space(.), "TOC ")]]'):
        while entry is not None and entry.tag == qn('w:p') and entry.xpath('./w:hyperlink'):
            props = entry.get_or_add_pPr()
            props.spacing_before = props.spacing_after = 0
            if entry.xpath('./w:r/w:fldChar[@w:fldCharType="end"]'):
                break
            entry = entry.getnext()

    # Contents entries can lose the spaces at hard line breaks in a title.
    # Repair only single-run links that exactly match the joined bookmark text.
    titles = {}
    for p in body.xpath('./w:p[w:bookmarkStart and w:r/w:br]'):
        for name in p.xpath('./w:bookmarkStart/@w:name'):
            titles[name] = p.text.strip()
    for link in body.xpath('./w:p/w:hyperlink[@w:anchor]'):
        title = titles.get(link.get(qn('w:anchor')))
        texts = link.xpath('./w:r/w:t')
        if title and len(texts) == 1 and texts[0].text == title.replace('\n', ''):
            texts[0].text = ' '.join(title.split())


def tidy_docx(path: Path) -> None:
    doc = Document(path)
    body = doc._element.body
    # A spacer just before a forced chapter break can occupy a page by itself.
    for p in body.xpath('./w:p[w:pPr/w:pageBreakBefore]'):
        if p.pPr.pageBreakBefore_val:
            _trim_spacers_before(p)
    if body.sectPr is not None:
        _trim_spacers_before(body.sectPr)

    # Calibre can retain white title text after dropping the book's background.
    for style in doc.styles.element.xpath('./w:style[@w:type="paragraph" and w:rPr/w:color[@w:val="FFFFFF"]]'):
        if not style.xpath('.//w:shd[@w:fill!="auto" and @w:fill!="FFFFFF"]'):
            style.xpath('./w:rPr/w:color')[0].set(qn('w:val'), 'auto')
            for shadow in style.xpath('./w:rPr/w:shadow'):
                shadow.set(qn('w:val'), 'off')

    _tidy_contents(body)
    doc.save(path)
