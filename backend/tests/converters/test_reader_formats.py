import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urljoin
from zipfile import ZipFile

import pytest
from defusedxml import ElementTree
from docx import Document
from PIL import Image

from converters import (
    CalibreComicConverter, CalibreConverter, CalibreDocumentConverter, CBZConverter,
    KindleDocumentConverter, PyPandocConverter, RenameConverter,
)
from converters._kindle_document import tidy_docx, tidy_text
from registry import registry


SAMPLES = Path(__file__).resolve().parents[3] / 'assets' / 'samples'
COMIC_TARGETS = {'epub', 'azw3', 'mobi', 'kepub'}
needs_comics = pytest.mark.skipif(
    not registry.get_converter('CalibreComicConverter'), reason='requires Calibre and ebook-meta'
)


@pytest.mark.parametrize('fmt', ['cbz', 'cb7', 'cbr'])
def test_comic_routes(tmp_path, fmt):
    assert CalibreComicConverter.get_formats_compatible_with(fmt.upper()) == COMIC_TARGETS
    for target in COMIC_TARGETS:
        assert CalibreComicConverter('input', str(tmp_path), fmt, target).can_convert()
        if registry.get_converter('CalibreComicConverter'):
            assert registry.get_converter_for_conversion(fmt, target) is CalibreComicConverter
    assert not CalibreComicConverter('input', str(tmp_path), fmt, 'fb2').can_convert()
    assert registry.get_converter_for_conversion(fmt, 'fb2') is None
    assert registry.get_converter_for_conversion(fmt, 'pdf') is CBZConverter
    assert registry.get_converter_for_conversion('cbz', 'zip') is RenameConverter
    assert registry.get_converter_for_conversion('zip', 'epub') is None


def _open_book(path: str, target: str) -> ZipFile:
    book = Path(path)
    if target == 'kepub':
        assert book.name.endswith('.kepub.epub')
    if target in {'mobi', 'azw3'}:
        # Reopen the Kindle output with Calibre so all readers can share spine checks.
        epub = book.with_suffix('.epub')
        subprocess.run(
            [CalibreConverter.calibre_path, str(book), str(epub)],
            capture_output=True, check=True, timeout=30,
        )
        book = epub
    return ZipFile(book)


def _spine(book: ZipFile):
    package = ElementTree.fromstring(book.read('content.opf'))
    items = {node.get('id'): node.get('href') for node in package.findall('.//{*}item')}
    for ref in package.findall('.//{*}itemref'):
        name = items[ref.get('idref')]
        yield name, ElementTree.fromstring(book.read(name))


@needs_comics
@pytest.mark.parametrize('target', sorted(COMIC_TARGETS))
def test_comic_cover_and_natural_page_order(safe_path_test_settings, target):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('a' * 32 + '.cbz')
    with ZipFile(source, 'w') as comic:
        for number, color in [(10, 'blue'), (2, 'lime'), (1, 'red')]:
            page = BytesIO()
            size = (800, 600) if number == 2 else (400, 600)
            Image.new('RGB', size, color).save(page, format='PNG')
            comic.writestr(f'page-{number}.png', page.getvalue())

    converter = CalibreComicConverter(str(source), str(dirs.output_dir), 'cbz', target)
    [result] = converter.convert()
    with _open_book(result, target) as book:
        if target == 'kepub':
            assert 'kobo.js' in book.namelist()
        pages = []
        for name, page in _spine(book):
            for image in page.findall('.//{*}image') + page.findall('.//{*}img'):
                src = image.get('src') or image.get('{http://www.w3.org/1999/xlink}href')
                with Image.open(BytesIO(book.read(unquote(urljoin(name, src))))) as im:
                    rgb = im.convert('RGB').getpixel((0, 0))
                    pages.append((im.size, rgb.index(max(rgb))))
        assert pages == [((400, 600), 0), ((800, 600), 1), ((400, 600), 2)]


@needs_comics
def test_single_page_mobi(safe_path_test_settings):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('b' * 32 + '.cbz')
    with ZipFile(SAMPLES / 'cbz.cbz') as sample, ZipFile(source, 'w') as comic:
        comic.writestr('1.png', sample.read('page-001.png'))
    [book] = CalibreComicConverter(str(source), str(dirs.output_dir), 'cbz', 'mobi').convert()
    assert Path(book).read_bytes()[60:68] == b'BOOKMOBI'


@needs_comics
def test_empty_comic_leaves_no_partial_book(safe_path_test_settings):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('c' * 32 + '.cbz')
    with ZipFile(source, 'w') as comic:
        comic.writestr('readme.txt', 'no pages')
    with pytest.raises(RuntimeError, match='no supported image pages'):
        CalibreComicConverter(str(source), str(dirs.output_dir), 'cbz', 'epub').convert()
    assert not list(dirs.output_dir.iterdir())


DOCUMENT_TARGETS = {'azw3', 'mobi', 'kepub'}
needs_documents = pytest.mark.skipif(
    not registry.get_converter('CalibreDocumentConverter'), reason='requires Calibre'
)


@pytest.mark.parametrize('fmt', ['docx', 'odt', 'rtf', 'html', 'htm', 'txt'])
def test_document_routes(tmp_path, fmt):
    assert CalibreDocumentConverter.get_formats_compatible_with(fmt.upper()) == DOCUMENT_TARGETS
    for target in DOCUMENT_TARGETS:
        assert CalibreDocumentConverter('input', str(tmp_path), fmt, target).can_convert()
        if registry.get_converter('CalibreDocumentConverter'):
            assert target in registry.get_compatible_formats_and_qualities(fmt)
            assert registry.get_converter_for_conversion(fmt, target) is CalibreDocumentConverter
    for target in ('epub', 'pdf', 'lrf'):
        assert not CalibreDocumentConverter('input', str(tmp_path), fmt, target).can_convert()
    assert registry.get_converter_for_conversion(fmt, 'epub') is PyPandocConverter
    assert registry.get_converter_for_conversion(fmt, 'lrf') is None


@needs_documents
@pytest.mark.parametrize('target', sorted(DOCUMENT_TARGETS))
@pytest.mark.parametrize('sample,first,last', [
    ('docx.docx', 'Some regular text', 'Table below'),
    ('odt.odt', 'UOML Sample-en', 'Case studies'),
    ('rtf.rtf', 'This is a test.', 'The end.'),
    ('reader-chapters.html', 'Morning in Zürich.', 'Evening in Montréal.'),
    ('txt.txt', 'Here is a sample text file.', 'Here is some other benefit'),
])
def test_reader_document_contents(safe_path_test_settings, target, sample, first, last):
    dirs = safe_path_test_settings
    fmt = Path(sample).suffix[1:]
    source = dirs.upload_dir / f"{'d' * 32}.{fmt}"
    shutil.copyfile(SAMPLES / sample, source)
    [result] = CalibreDocumentConverter(str(source), str(dirs.output_dir), fmt, target).convert()
    with _open_book(result, target) as book:
        text = ' '.join(''.join(page.find('{*}body').itertext()) for _, page in _spine(book))
        text = ' '.join(text.split())
        assert text.index(first) < text.index(last)
        if target == 'kepub':
            assert any(b'koboSpan' in book.read(name) for name, _ in _spine(book))


@needs_documents
def test_html_reader_cannot_include_neighboring_uploads(safe_path_test_settings):
    dirs = safe_path_test_settings
    other = dirs.upload_dir / ('a' * 32 + '.html')
    other.write_text('<p>Different book</p>')
    source = dirs.upload_dir / ('b' * 32 + '.html')
    source.write_text(f'<p>My book</p><a href="{other.name}">Read more</a>')
    [result] = CalibreDocumentConverter(str(source), str(dirs.output_dir), 'html', 'kepub').convert()
    with _open_book(result, 'kepub') as book:
        text = ''.join(''.join(page.itertext()) for _, page in _spine(book))
        assert 'My book' in text and 'Different book' not in text


@pytest.mark.parametrize('fmt', ['mobi', 'azw3'])
def test_kindle_document_routes(tmp_path, fmt):
    assert KindleDocumentConverter.get_formats_compatible_with(fmt.upper()) == {'docx', 'txt'}
    assert not KindleDocumentConverter('input', str(tmp_path), fmt, 'html').can_convert()
    assert registry.get_converter_for_conversion(fmt, 'html') is None
    assert registry.get_converter_for_conversion('lrf', 'docx') is None
    if registry.get_converter('CalibreConverter'):
        assert registry.get_converter_for_conversion(fmt, 'epub') is CalibreConverter


@pytest.mark.skipif(not registry.get_converter('KindleDocumentConverter'), reason='requires Calibre')
@pytest.mark.parametrize('fmt', ['mobi', 'azw3'])
@pytest.mark.parametrize('target', ['docx', 'txt'])
def test_kindle_language_chapters(safe_path_test_settings, fmt, target):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / f"{'a' * 32}.{fmt}"
    shutil.copyfile(SAMPLES / f'{fmt}.{fmt}', source)
    assert target in registry.get_compatible_formats_and_qualities(fmt)
    converter = registry.get_converter_for_conversion(fmt, target)
    assert converter is KindleDocumentConverter
    [result] = converter(str(source), str(dirs.output_dir), fmt, target).convert()
    assert Path(result) == dirs.output_dir / f'{source.stem}.{target}'
    if target == 'docx':
        doc = Document(result)
        paragraphs = doc.paragraphs
        assert paragraphs[-1].text.strip()
        entry = next(p for p in paragraphs[:5] if p.text == 'Around the World in 28 Languages')
        assert entry.paragraph_format.space_before == 0
        title = next(p for p in paragraphs if p.text.startswith('Around the\n'))
        assert not title.style.element.xpath('./w:rPr/w:color[@w:val="FFFFFF"]')
        assert doc._element.body.xpath('.//w:drawing')
        assert doc._element.body.xpath('.//w:hyperlink[@w:anchor]')
        text = ' '.join(p.text for p in paragraphs)
    else:
        text = Path(result).read_text(encoding='utf-8')
        assert '\n\n\n' not in text
    # Match body text rather than chapter titles repeated in the contents.
    text = ' '.join(text.split())
    assert text.index('Все люди') < text.index('Alle Menschen') < text.index('Tous les êtres humains')
    assert '\ufffd' not in text


def test_kindle_text_preserves_indentation_and_line_breaks(tmp_path):
    path = tmp_path / 'book.txt'
    path.write_bytes(b'\r\n  First\r\n\tSecond\r\n \r\n\r\n\r\nThird\r\n\r\n')
    tidy_text(path)
    assert path.read_text() == '  First\n\tSecond\n\nThird\n'


def test_kindle_spacers_preserve_cover_and_chapter_breaks(tmp_path):
    path = tmp_path / 'book.docx'
    doc = Document()
    page = BytesIO()
    Image.new('RGB', (20, 30), 'red').save(page, format='PNG')
    doc.add_picture(page)
    doc.add_paragraph('\u00a0')
    doc.add_paragraph('Chapter one').paragraph_format.page_break_before = True
    doc.add_paragraph('')
    doc.add_paragraph('Last line')
    doc.add_paragraph('  ').paragraph_format.page_break_before = True
    doc.save(path)

    tidy_docx(path)
    book = Document(path)
    assert len(book.inline_shapes) == 1
    assert [p.text for p in book.paragraphs] == ['', 'Chapter one', '', 'Last line']
    assert book.paragraphs[1].paragraph_format.page_break_before
