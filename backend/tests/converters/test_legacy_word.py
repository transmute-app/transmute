from pathlib import Path
from zipfile import ZipFile

import pymupdf
import pytest
from defusedxml import ElementTree
from docx import Document

from converters import IWorkConverter, LegacyWordConverter, PyPandocConverter, _libreoffice
from registry import registry


needs_writer = pytest.mark.skipif(not LegacyWordConverter.can_register(), reason='requires Writer')


def test_word_routes(tmp_path):
    targets = {'docx', 'odt', 'pdf', 'txt'}
    assert LegacyWordConverter.get_formats_compatible_with('DOC') == targets
    assert not LegacyWordConverter('file', str(tmp_path), 'doc', 'html').can_convert()
    assert not LegacyWordConverter.get_formats_compatible_with('docx')
    assert registry.get_converter_for_conversion('doc', 'html') is None
    assert registry.get_converter_for_conversion('docx', 'pdf') is PyPandocConverter
    if registry.get_converter('IWorkConverter'):
        assert registry.get_converter_for_conversion('pages', 'doc') is IWorkConverter
    if registry.get_converter('LegacyWordConverter'):
        assert set(registry.get_compatible_formats_and_qualities('doc')) == targets


def test_linux_without_writer(tmp_path, monkeypatch):
    monkeypatch.setattr(_libreoffice, 'soffice_available', lambda: True)
    monkeypatch.setattr(_libreoffice.sys, 'platform', 'linux')
    monkeypatch.setattr(_libreoffice, 'soffice_path', str(tmp_path / 'program' / 'soffice'))
    assert not LegacyWordConverter.can_register()


@needs_writer
def test_word_table_page_break_and_unicode(safe_path_test_settings):
    dirs = safe_path_test_settings
    original = dirs.tmp_dir / ('a' * 32 + '.docx')
    document = Document()
    document.add_paragraph('First page')
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = 'City'
    table.cell(0, 1).text = 'Київ'
    document.add_page_break()
    document.add_paragraph('Second page')
    document.save(original)
    source = _libreoffice.run_soffice(str(original), str(dirs.upload_dir), 'doc')

    def export(target):
        converter = registry.get_converter_for_conversion('doc', target)
        assert converter is LegacyWordConverter
        [path] = converter(source, str(dirs.output_dir), 'doc', target).convert()
        assert Path(path) == dirs.output_dir / f'{original.stem}.{target}'
        return Path(path)

    assert Document(export('docx')).tables[0].cell(0, 1).text == 'Київ'
    with ZipFile(export('odt')) as package:
        root = ElementTree.fromstring(package.read('content.xml'))
        cells = root.findall('.//{*}table-cell')
        assert [''.join(cell.itertext()) for cell in cells] == ['City', 'Київ']
    with pymupdf.open(export('pdf')) as pdf:
        first, second = [page.get_text() for page in pdf]
        assert 'First page' in first and 'Київ' in first
        assert 'Second page' in second
    text = export('txt').read_text(encoding='utf-8')
    assert text.index('First page') < text.index('Київ') < text.index('Second page')


@needs_writer
def test_malformed_doc_cannot_return_stale_output(safe_path_test_settings):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('b' * 32 + '.doc')
    source.write_text('Not a binary Word document')
    target = dirs.output_dir / f'{source.stem}.pdf'
    target.write_bytes(b'previous')
    converter = LegacyWordConverter(str(source), str(dirs.output_dir), 'doc', 'pdf')
    assert converter.convert(overwrite=False) == [str(target)]
    with pytest.raises(RuntimeError, match='could not convert'):
        converter.convert()
    assert target.read_bytes() == b'previous'
    assert list(dirs.output_dir.iterdir()) == [target]
