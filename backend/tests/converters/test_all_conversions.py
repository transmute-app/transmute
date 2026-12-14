"""
Dynamic test suite that exercises every supported conversion path
using real sample files from assets/samples/.

For each sample file whose extension is recognized by the registry,
this module parametrizes a test case for every compatible output format.
The test copies the sample into a temporary directory, instantiates
the appropriate converter, runs the conversion, and checks the output files.
"""

import shutil
import uuid
from pathlib import Path

import pytest

from core import get_file_extension, detect_media_type
from registry import registry

SAMPLES_DIR = Path(__file__).resolve().parents[3] / "assets" / "samples"


def _collect_conversion_cases() -> list[tuple[str, str, str, str]]:
    """
    Walk assets/samples/ and yield (sample_filename, input_format, output_format,
    converter_name) tuples for every conversion the registry supports.
    """
    cases: list[tuple[str, str, str, str]] = []
    if not SAMPLES_DIR.is_dir():
        return cases

    for sample in sorted(SAMPLES_DIR.iterdir()):
        if not sample.is_file():
            continue

        ext = get_file_extension(sample.name)
        if not ext:
            continue

        # Use detect_media_type for formats that need content inspection
        # (e.g. p7m containers), otherwise use extension-based lookup.
        if ext == 'p7m':
            input_fmt = detect_media_type(sample)
        else:
            input_fmt = registry.get_normalized_format(ext)
        compatible = registry.get_compatible_formats_and_qualities(input_fmt).keys()

        for output_fmt in sorted(compatible):
            converter_cls = registry.get_converter_for_conversion(input_fmt, output_fmt)
            converter_name = converter_cls.__name__ if converter_cls else "Unknown"
            cases.append((sample.name, input_fmt, output_fmt, converter_name))

    return cases


CONVERSION_CASES = _collect_conversion_cases()


@pytest.mark.parametrize(
    "sample_name, input_fmt, output_fmt, converter_name",
    CONVERSION_CASES,
    ids=[f"{cname}:{name}:{ifmt}->{ofmt}" for name, ifmt, ofmt, cname in CONVERSION_CASES],
)
def test_conversion(sample_name, input_fmt, output_fmt, converter_name, safe_path_test_settings):
    """Convert a sample file to every compatible output format."""
    if output_fmt == "cbz" and sample_name in {
        "pdf.pdf", "pdfa.pdf", "pdfe.pdf", "pdfua.pdf", "pdfvt.pdf", "pdfx.pdf",
    }:
        pytest.skip("This PDF has no extractable images for CBZ")

    src = SAMPLES_DIR / sample_name

    # Place the file inside the uploads dir with a hex filename so that
    # validate_safe_path (called by some converters) is satisfied.
    ext = get_file_extension(sample_name)
    hex_name = uuid.uuid4().hex
    dest = safe_path_test_settings.upload_dir / (f"{hex_name}.{ext}" if ext else hex_name)
    shutil.copy2(src, dest)

    converter_cls = registry.get_converter_for_conversion(input_fmt, output_fmt)
    assert converter_cls is not None, (
        f"Registry returned no converter for {input_fmt} -> {output_fmt}"
    )

    output_dir = safe_path_test_settings.output_dir

    converter = converter_cls(
        input_file=str(dest),
        output_dir=str(output_dir),
        input_type=input_fmt,
        output_type=output_fmt,
    )

    assert converter.can_convert(), (
        f"{converter_cls.__name__} reports it cannot convert {input_fmt} -> {output_fmt}"
    )

    # These full-length samples exceed the sticker formats' three-second limit.
    # Short video success cases live in test_sticker_export.py.
    if output_fmt in {"tgs", "telegram-webm"} and sample_name in {"gif.gif", "mp4.mp4", "webm.webm"}:
        with pytest.raises(ValueError, match="3 seconds or less"):
            converter.convert()
        assert not list(output_dir.iterdir())
        return

    # Run at low quality to speed up the suite.
    output_files = converter.convert(quality="low")

    assert output_files, "convert() returned an empty list"
    for fpath in output_files:
        p = Path(fpath)
        assert p.is_file(), f"Output file does not exist: {fpath}"
        if sample_name == "pdf-imgheavy.pdf" and output_fmt in {"txt", "md"}:
            # This fixture contains only images. Text extraction does not run OCR.
            assert p.suffix == f".{output_fmt}"
            assert p.read_bytes() == b""
        else:
            assert p.stat().st_size > 0, f"Output file is empty: {fpath}"
