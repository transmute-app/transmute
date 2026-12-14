import re
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from converters.cbz_convert import CBZConverter
from converters.rename_converter import RenameConverter
from registry import registry


def _make_png_bytes(color: tuple[int, int, int]) -> bytes:
    buf = BytesIO()
    Image.new('RGB', (16, 12), color).save(buf, format='PNG')
    return buf.getvalue()


def test_registry_resolves_zip_to_pdf_with_cbz_converter_and_keeps_rename():
    assert 'pdf' in registry.get_compatible_formats_and_qualities('zip')
    assert registry.get_converter_for_conversion('zip', 'pdf') is CBZConverter
    assert registry.get_converter_for_conversion('zip', 'cbz') is RenameConverter


def test_zip_to_pdf_combines_sorted_images_and_skips_metadata(tmp_path):
    zip_path = tmp_path / 'photos.zip'
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.writestr('folder.png/', '')
        zf.writestr('__MACOSX/._page2.png', b'not-an-image')
        zf.writestr('notes.txt', b'ignored')
        zf.writestr('02_second.png', _make_png_bytes((0, 0, 255)))
        zf.writestr('nested/01_first.png', _make_png_bytes((255, 0, 0)))

    output_dir = tmp_path / 'out'
    output_dir.mkdir()
    converter = CBZConverter(str(zip_path), str(output_dir), 'zip', 'pdf')
    assert converter.can_convert()

    outputs = converter.convert()
    assert len(outputs) == 1
    out_pdf = Path(outputs[0])
    assert out_pdf.exists()
    assert out_pdf.suffix == '.pdf'

    pdf_bytes = out_pdf.read_bytes()
    assert pdf_bytes.startswith(b'%PDF-')
    assert len(re.findall(br'/Type\s*/Page\b(?!s)', pdf_bytes)) == 2


def test_zip_without_images_raises_runtime_error(tmp_path):
    zip_path = tmp_path / 'docs.zip'
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.writestr('readme.txt', b'hello')

    output_dir = tmp_path / 'out'
    output_dir.mkdir()
    converter = CBZConverter(str(zip_path), str(output_dir), 'zip', 'pdf')
    with pytest.raises(RuntimeError, match='no supported image files'):
        converter.convert()
