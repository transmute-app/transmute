"""
Dynamic test suite that exercises every supported conversion path
using real sample files from assets/samples/.

For each sample file whose extension is recognized by the registry,
this module parametrizes a test case for every compatible output format.
The test copies the sample into a temporary directory, instantiates
the appropriate converter, runs the conversion, and checks the output files.
"""

import os
import shutil
import uuid
import wave
from pathlib import Path

import pytest
from PIL import Image

from core import get_file_extension, detect_media_type
from registry import ConverterRegistry, registry
from registry.registry import WEB_ALIAS_BASE_FORMATS
from tests.extended_outputs import assert_valid_output

SAMPLES_DIR = Path(__file__).resolve().parents[3] / "assets" / "samples"


def _collect_conversion_cases() -> list[tuple[str, str, str, str]]:
    """
    Walk assets/samples/ and yield (sample_filename, input_format, output_format,
    converter_name) tuples for every conversion the registry supports.
    """
    # Check every Docker shard before parametrization. A missing dependency
    # would otherwise change both the cases and their shard assignments.
    if os.environ.get("TRANSMUTE_REQUIRE_ALL_TOOLS") == "1":
        expected = ConverterRegistry(skip_unregisterable=False).converters
        missing = expected.keys() - registry.converters.keys()
        if missing:
            pytest.fail(f"Docker failed to register converters: {', '.join(sorted(missing))}")

    cases: list[tuple[str, str, str, str]] = []
    extra_cases: list[tuple[str, str, str, str]] = []
    if not SAMPLES_DIR.is_dir():
        return cases

    for sample in sorted(SAMPLES_DIR.iterdir()):
        if not sample.is_file():
            continue

        ext = get_file_extension(sample.name)
        if not ext:
            continue

        # Keep generic PDF routes (including vector exports) and append only
        # additional targets exposed by subtype or compound-suffix detection.
        detected = detect_media_type(sample)
        base = detected if ext == "p7m" else registry.get_normalized_format(ext)
        covered = set()
        for input_fmt in dict.fromkeys((base, detected)):
            target = cases if input_fmt == base else extra_cases
            compatible = registry.get_compatible_formats_and_qualities(input_fmt)
            for output_fmt in sorted(compatible.keys() - covered):
                converter_cls = registry.get_converter_for_conversion(input_fmt, output_fmt)
                converter_name = converter_cls.__name__ if converter_cls else "Unknown"
                target.append((sample.name, input_fmt, output_fmt, converter_name))
            covered.update(compatible)

    return cases + extra_cases


CONVERSION_CASES = _collect_conversion_cases()


def _conversion_cases_with_quality():
    for name, ifmt, ofmt, cname in CONVERSION_CASES:
        yield pytest.param(name, ifmt, ofmt, "low", cname, id=f"{cname}:{name}:{ifmt}->{ofmt}")

    # Run the additional presets on small examples, once per implementation.
    representatives = {
        ("amr.amr", "mp3"), ("drawio.drawio", "jpeg"), ("dxf.dxf", "png"),
        ("3g2.3g2", "mp4"), ("odp.odp", "jpeg"), ("glb.glb", "jpeg"),
        ("ogg.ogg", "mp3"), ("mp3.mp3", "ogg"), ("png.png", "jpeg"), ("pdf.pdf", "jpeg"),
    }
    for name, ifmt, ofmt, cname in CONVERSION_CASES:
        if (name, ofmt) in representatives:
            qualities = registry.get_compatible_formats_and_qualities(ifmt)[ofmt]
            for quality in sorted(qualities - {"low"}):
                yield pytest.param(name, ifmt, ofmt, quality, cname, id=f"{cname}:{name}:{ifmt}->{ofmt}:{quality}")


@pytest.mark.parametrize("sample_name, input_fmt, output_fmt, quality, implementation", list(_conversion_cases_with_quality()))
def test_conversion(sample_name, input_fmt, output_fmt, quality, implementation, safe_path_test_settings):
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

    assert converter_cls.__name__ == implementation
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

    output_files = converter.convert(quality=quality)

    assert output_files, "convert() returned an empty list"
    for fpath in output_files:
        p = Path(fpath)
        assert p.is_file(), f"Output file does not exist: {fpath}"
        if sample_name == "pdf-imgheavy.pdf" and output_fmt in {"txt", "md"}:
            # This fixture contains only images. Text extraction does not run OCR.
            assert p.suffix == f".{output_fmt}"
            assert p.read_bytes() == b""
        else:
            assert_valid_output(p, output_fmt)


def test_registered_conversion_inputs_have_samples():
    # Downloader-only web aliases use their base MP4/M4A fixtures. Compound
    # signed inputs (p7m/pdf etc.) count towards their registered container.
    covered = {registry.get_normalized_format(fmt) for _, fmt, _, _ in CONVERSION_CASES}
    registered = {
        registry.get_normalized_format(WEB_ALIAS_BASE_FORMATS.get(fmt, fmt))
        for fmt in registry.input_format_map
    }
    assert not (registered - covered), f"Missing conversion samples: {sorted(registered - covered)}"


@pytest.mark.parametrize("payload", [b"", b"\x89PNG\r\n\x1a\n"], ids=["empty", "truncated"])
def test_invalid_image_conversion(payload, safe_path_test_settings):
    settings = safe_path_test_settings
    src = settings.upload_dir / f"{uuid.uuid4().hex}.png"
    src.write_bytes(payload)
    converter = registry.get_converter_for_conversion("png", "jpeg")
    with pytest.raises(RuntimeError, match="Image conversion failed"):
        converter(str(src), str(settings.output_dir), "png", "jpeg").convert()
    assert not list(settings.output_dir.iterdir())


def _round_trip(src, intermediate, settings):
    original = src.suffix[1:]
    for before, after in [(original, intermediate), (intermediate, original)]:
        converter = registry.get_converter_for_conversion(before, after)
        [output] = converter(str(src), str(settings.output_dir), before, after).convert()
        assert_valid_output(Path(output), after)
        src = Path(output)
    return src


def test_png_bmp_round_trip(safe_path_test_settings):
    src = safe_path_test_settings.upload_dir / f"{uuid.uuid4().hex}.png"
    image = Image.frombytes("RGB", (17, 10), bytes(range(255)) * 2)
    image.save(src)
    with Image.open(_round_trip(src, "bmp", safe_path_test_settings)) as result:
        assert result.size == image.size
        assert result.convert("RGB").tobytes() == image.tobytes()


@pytest.mark.skipif(registry.get_converter_for_conversion("wav", "flac") is None, reason="FFmpeg unavailable")
def test_wav_flac_round_trip(safe_path_test_settings):
    src = safe_path_test_settings.upload_dir / f"{uuid.uuid4().hex}.wav"
    samples = bytes(range(256)) * 64
    with wave.open(str(src), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(samples)
    with wave.open(str(_round_trip(src, "flac", safe_path_test_settings)), "rb") as result:
        assert (result.getnchannels(), result.getsampwidth(), result.getframerate()) == (1, 2, 16000)
        assert result.readframes(result.getnframes()) == samples
