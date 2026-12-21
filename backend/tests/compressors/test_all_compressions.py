"""
Dynamic test suite that exercises every supported compression path
using real sample files from assets/samples/.

For each sample file whose extension is recognized by the compressor
registry, this module parametrizes a test case for that format. The
test copies the sample into a temporary directory, instantiates the
appropriate compressor, runs the compression, and checks the output.

This file is intentionally excluded from ``make test`` (see Makefile);
run it explicitly with::

    python3 -m pytest backend/tests/compressors/test_all_compressions.py
"""

import os
import shutil
import uuid
from pathlib import Path

import pytest
from PIL import Image

from core import get_file_extension, detect_media_type
from registry import CompressorRegistry, compressor_registry
from tests.extended_outputs import assert_valid_output

SAMPLES_DIR = Path(__file__).resolve().parents[3] / "assets" / "samples"


def _collect_compression_cases() -> list[tuple[str, str, str]]:
    """
    Walk assets/samples/ and yield (sample_filename, media_format,
    compressor_name) tuples for every format the compressor registry supports.
    """
    if os.environ.get("TRANSMUTE_REQUIRE_ALL_TOOLS") == "1":
        expected = CompressorRegistry(skip_unregisterable=False).compressors
        missing = expected.keys() - compressor_registry.compressors.keys()
        if missing:
            pytest.fail(f"Docker failed to register compressors: {', '.join(sorted(missing))}")

    cases: list[tuple[str, str, str]] = []
    if not SAMPLES_DIR.is_dir():
        return cases

    for sample in sorted(SAMPLES_DIR.iterdir()):
        if not sample.is_file():
            continue

        ext = get_file_extension(sample.name)
        if not ext:
            continue

        # Mirror the converter test: use detect_media_type for container
        # formats that need content inspection (e.g. p7m); otherwise use
        # the registry's extension-based normalization.
        if ext == 'p7m':
            media_fmt = detect_media_type(sample)
        else:
            media_fmt = compressor_registry.get_normalized_format(ext)

        compressor_cls = compressor_registry.get_compressor_for_format(media_fmt)
        if compressor_cls is None:
            continue

        cases.append((sample.name, media_fmt, compressor_cls.__name__))

    return cases


COMPRESSION_CASES = _collect_compression_cases()


def _compression_cases_with_levels():
    for name, fmt, cname in COMPRESSION_CASES:
        yield pytest.param(name, fmt, "max", cname, id=f"{cname}:{name}:{fmt}")

    # The matrix already covers max. Exercise the remaining presets on one
    # representative sample per compressor without shifting the base shards.
    for name, fmt, cname in COMPRESSION_CASES:
        if name in {"jpeg.jpeg", "pdf-imgheavy.pdf", "mp3.mp3"}:
            for level in sorted(compressor_registry.get_compression_levels_for_format(fmt) - {"max"}):
                yield pytest.param(name, fmt, level, cname, id=f"{cname}:{name}:{fmt}:{level}")


@pytest.mark.parametrize("sample_name, media_fmt, level, implementation", list(_compression_cases_with_levels()))
def test_compression(sample_name, media_fmt, level, implementation, safe_path_test_settings):
    """Compress a sample file using its registered compressor."""
    src = SAMPLES_DIR / sample_name

    # Place the file inside the uploads dir with a hex filename so that
    # validate_safe_path (called by some compressors) is satisfied.
    ext = get_file_extension(sample_name)
    hex_name = uuid.uuid4().hex
    dest = safe_path_test_settings.upload_dir / (f"{hex_name}.{ext}" if ext else hex_name)
    shutil.copy2(src, dest)

    compressor_cls = compressor_registry.get_compressor_for_format(media_fmt)
    assert compressor_cls is not None, (
        f"Registry returned no compressor for {media_fmt}"
    )

    output_dir = safe_path_test_settings.output_dir

    assert compressor_cls.__name__ == implementation
    compressor = compressor_cls(
        input_file=str(dest),
        output_dir=str(output_dir),
        media_type=media_fmt,
    )

    assert compressor.can_compress(), (
        f"{compressor_cls.__name__} reports it cannot compress {media_fmt}"
    )

    [output] = compressor.compress(compression_level=level)
    path = Path(output)
    assert_valid_output(path, media_fmt)
    assert path.stat().st_size <= src.stat().st_size
    if sample_name == "pdf-imgheavy.pdf" and level == "max":
        assert path.stat().st_size < src.stat().st_size


def test_registered_compression_inputs_have_samples():
    covered = {fmt for _, fmt, _ in COMPRESSION_CASES}
    registered = {compressor_registry.get_normalized_format(fmt) for fmt in compressor_registry.get_formats()}
    assert not (registered - covered), f"Missing compression samples: {sorted(registered - covered)}"


def test_compressible_png_shrinks_losslessly(safe_path_test_settings):
    settings = safe_path_test_settings
    src = settings.upload_dir / f"{uuid.uuid4().hex}.png"
    image = Image.new("RGB", (128, 128), "steelblue")
    image.save(src, compress_level=0)
    compressor = compressor_registry.get_compressor_for_format("png")
    [output] = compressor(str(src), str(settings.output_dir), "png").compress(compression_level="max")
    assert Path(output).stat().st_size < src.stat().st_size
    with Image.open(output) as result:
        assert result.format == "PNG" and result.size == image.size
        assert result.tobytes() == image.tobytes()


def test_malformed_image_compression(safe_path_test_settings):
    settings = safe_path_test_settings
    src = settings.upload_dir / f"{uuid.uuid4().hex}.png"
    src.write_bytes(b"not an image")
    compressor = compressor_registry.get_compressor_for_format("png")
    with pytest.raises(RuntimeError, match="Image compression failed"):
        compressor(str(src), str(settings.output_dir), "png").compress()
    assert not list(settings.output_dir.iterdir())
