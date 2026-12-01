"""Regression tests for converter resource-access hardening.

Covers the pandoc include-directive local file read (GHSA-q3fc-r99p-5gj7) and
the WeasyPrint external resource fetch (GHSA-jcqc-6m64-4xv6).
"""

from contextlib import closing

import pymupdf
import pytest
from PIL import Image

from converters.pypandoc_convert import PyPandocConverter
from converters.safe_resources import make_safe_url_fetcher


def _pandoc_available() -> bool:
    """pypandoc imports fine without the pandoc binary, so probe for the binary."""
    try:
        import pypandoc
        pypandoc.get_pandoc_path()
        return True
    except Exception:
        return False


requires_pandoc = pytest.mark.skipif(
    not _pandoc_available(),
    reason="The pandoc binary is not installed.",
)


def _make_converter(tmp_path, input_type='rst', output_type='txt'):
    return PyPandocConverter(
        input_file=str(tmp_path / f'in.{input_type}'),
        output_dir=str(tmp_path),
        input_type=input_type,
        output_type=output_type,
    )


@pytest.mark.parametrize('output_type', ['txt', 'html', 'docx', 'pdf'])
def test_pandoc_always_runs_sandboxed(tmp_path, output_type):
    """--sandbox must be present for every output format."""
    converter = _make_converter(tmp_path, output_type=output_type)
    source = tmp_path / 'in.rst'
    source.write_text('content')

    assert '--sandbox' in converter._build_extra_args(str(source))


@pytest.mark.parametrize('scheme_url', [
    'http://169.254.169.254/latest/meta-data/iam/security-credentials/',
    'https://internal.svc.cluster.local/admin',
    'file:///etc/passwd',
    'file:///proc/self/environ',
    '//evil.example/x.png',
    '/app/.env',
])
def test_renderer_refuses_external_resources(scheme_url):
    with pytest.raises(ValueError, match="disallowed protocol|Not an absolute URI"):
        make_safe_url_fetcher().fetch(scheme_url)


def test_renderer_allows_inline_data_uris():
    """Inline email/document media arrives as data: URIs and must still render."""
    with closing(make_safe_url_fetcher().fetch('data:text/plain;base64,aGVsbG8=')) as response:
        assert response.read() == b'hello'


@requires_pandoc
def test_docx_to_pdf_preserves_embedded_image(tmp_path):
    import pypandoc

    image_path = tmp_path / 'figure.png'
    with Image.new('RGB', (16, 12), 'blue') as image:
        image.save(image_path)
    source = tmp_path / 'in.docx'
    pypandoc.convert_text(
        f'![Figure]({image_path.as_uri()})', 'docx', format='markdown', outputfile=str(source),
    )

    output, = _make_converter(tmp_path, 'docx', 'pdf').convert()
    with pymupdf.open(output) as pdf:
        assert len(pdf[0].get_images()) == 1


@requires_pandoc
def test_pandoc_include_directive_cannot_read_local_file(tmp_path):
    """End-to-end: an include directive must not pull in an unrelated file."""
    pypandoc = pytest.importorskip('pypandoc')

    secret = tmp_path / 'secret.txt'
    secret.write_text('TRANSMUTE_SECRET_MARKER')
    source = tmp_path / 'in.rst'
    source.write_text(f'BEFORE\n\n.. include:: {secret}\n\nAFTER\n')

    converter = _make_converter(tmp_path, output_type='txt')
    output = pypandoc.convert_file(
        str(source),
        'plain',
        format='rst',
        extra_args=converter._build_extra_args(str(source)),
    )

    assert 'TRANSMUTE_SECRET_MARKER' not in output
    assert 'BEFORE' in output


def test_markdown_remote_images_are_dropped(tmp_path):
    """Sandboxed pandoc aborts on unfetchable images, so they must not survive."""
    converter = _make_converter(tmp_path, input_type='md')
    content = '# Title\n\n![GitHub Stars](https://img.shields.io/github/stars/x/y?style=flat)\n'

    sanitized = converter._sanitize_markdown_content(content, tmp_path)

    assert 'img.shields.io' not in sanitized
    assert 'GitHub Stars' in sanitized


def test_markdown_local_and_inline_images_are_kept(tmp_path):
    converter = _make_converter(tmp_path, input_type='md')
    (tmp_path / 'local.png').write_bytes(b'\x89PNG')
    content = (
        '![local](local.png)\n'
        '![inline](data:image/png;base64,iVBORw0KGgo=)\n'
        '![missing](absent.png)\n'
    )

    sanitized = converter._sanitize_markdown_content(content, tmp_path)

    assert '![local](local.png)' in sanitized
    assert 'data:image/png;base64' in sanitized
    assert 'absent.png' not in sanitized

