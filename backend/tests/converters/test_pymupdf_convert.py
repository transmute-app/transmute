from io import BytesIO
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from registry import registry


def test_png_to_pdf_uses_pymupdf_and_creates_pdf(tmp_path):
    source = tmp_path / 'sample.png'
    Image.new('RGBA', (24, 18), (255, 0, 0, 128)).save(source)

    converter_cls = registry.get_converter_for_conversion('png', 'pdf')
    assert converter_cls is not None
    assert converter_cls.__name__ == 'PyMuPDFConverter'

    output_dir = tmp_path / 'output'
    converter = converter_cls(
        input_file=str(source),
        output_dir=str(output_dir),
        input_type='png',
        output_type='pdf',
    )

    output_files = converter.convert()

    assert len(output_files) == 1
    output_path = Path(output_files[0])
    assert output_path.exists()
    assert output_path.suffix == '.pdf'

    with pymupdf.open(output_path) as document:
        assert document.page_count == 1
        assert document[0].rect.width > 0
        assert document[0].rect.height > 0


def test_pdfa_to_pdf_is_supported_and_creates_pdf(tmp_path):
    source = tmp_path / 'sample.pdf'
    with pymupdf.open() as document:
        document.new_page(width=72, height=72)
        document.save(source)

    output_dir = tmp_path / 'output'
    converter = registry.get_converter('PyMuPDFConverter')(
        input_file=str(source),
        output_dir=str(output_dir),
        input_type='pdf/a',
        output_type='pdf',
    )

    assert converter.can_convert()

    output_files = converter.convert()

    assert len(output_files) == 1
    output_path = Path(output_files[0])
    assert output_path.exists()
    assert output_path.suffix == '.pdf'

    with pymupdf.open(output_path) as document:
        assert document.page_count == 1


def test_registry_prefers_pymupdf_for_pdfa_to_pdf():
    converter_cls = registry.get_converter_for_conversion('pdf/a', 'pdf')
    assert converter_cls is not None
    assert converter_cls.__name__ == 'PyMuPDFConverter'


@pytest.mark.parametrize(('fmt', 'quality', 'dpi'), [('png', 'low', 100), ('jpeg', 'high', 300)])
def test_pdf_raster_preserves_translucent_colors(tmp_path, fmt, quality, dpi):
    source = tmp_path / 'layers.pdf'
    with pymupdf.open() as doc:
        for color in [(1, 0.5, 0), (0.2, 0.4, 1)]:
            page = doc.new_page(width=54, height=36)
            page.draw_circle((24, 18), 12, color=None, fill=color, fill_opacity=0.5)
        doc.save(source)

    converter = registry.get_converter('PyMuPDFConverter')(str(source), str(tmp_path), 'pdf', fmt)
    paths = converter.convert(quality=quality)
    assert [Path(p).name for p in paths] == [f'layers-page-001.{fmt}', f'layers-page-002.{fmt}']
    with pymupdf.open(source) as doc:
        for page, path in zip(doc, paths, strict=True):
            pixmap = page.get_pixmap(dpi=dpi, alpha=True)
            with Image.open(BytesIO(pixmap.tobytes('png'))) as reference, Image.open(path) as actual:
                if fmt == 'jpeg':
                    white = Image.new('RGB', reference.size, 'white')
                    white.paste(reference, mask=reference.getchannel('A'))
                    encoded = BytesIO()
                    white.save(encoded, 'JPEG', quality=95, optimize=True)
                    assert Path(path).read_bytes() == encoded.getvalue()
                else:
                    assert actual.mode == reference.mode == 'RGBA'
                    assert actual.size == reference.size
                    assert actual.tobytes() == reference.tobytes()
