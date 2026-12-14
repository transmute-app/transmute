from pathlib import Path

import pytest
from PIL import EpsImagePlugin, Image

from converters.pillow_convert import PillowConverter


def test_eps_to_png_with_ghostscript_disabled_in_parent(tmp_path, monkeypatch):
    if "png" not in PillowConverter.get_formats_compatible_with("eps"):
        pytest.skip("EPS rendering requires Ghostscript")
    monkeypatch.setattr(EpsImagePlugin, "gs_binary", False)
    source = tmp_path / "red square.eps"
    with Image.new("RGB", (8, 8), "red") as image:
        image.save(source)

    converter = PillowConverter(str(source), str(tmp_path), "eps", "png")
    (output,) = converter.convert()

    assert EpsImagePlugin.gs_binary is False
    with Image.open(output) as image:
        assert image.format == "PNG"
        assert image.size == (8, 8)
        assert image.convert("RGB").getpixel((4, 4)) == (255, 0, 0)


@pytest.mark.parametrize("output_type", ["png", "apng"])
def test_integer_tiff_to_png_preserves_16_bit_clipping(tmp_path, output_type):
    source = tmp_path / "integer.tiff"
    with Image.new("I", (5, 1)) as image:
        image.putdata([-1, 0, 50_000, 65_535, 100_000])
        image.save(source)

    converter = PillowConverter(str(source), str(tmp_path), "tiff", output_type)
    (output,) = converter.convert()

    with Image.open(output) as image:
        assert image.format == "PNG"
        assert [image.getpixel((x, 0)) for x in range(5)] == [
            0, 0, 50_000, 65_535, 65_535,
        ]


def _save_16_bit_grayscale_bands(path):
    # Four 8 pixel wide bands, so lossy encoders keep a flat center pixel.
    image = Image.new("I;16", (32, 8))
    image.putdata([[0, 256, 32_768, 65_535][x // 8] for _ in range(8) for x in range(32)])
    image.save(path)


@pytest.mark.parametrize(
    "output_type",
    ["jpeg", "mpo", "bmp", "dib", "tga", "pcx", "sgi", "dds", "webp", "gif", "qoi", "avif", "jxl"],
)
def test_16_bit_grayscale_png_scales_to_8_bit_output(tmp_path, output_type):
    source = tmp_path / "gray16.png"
    _save_16_bit_grayscale_bands(source)

    converter = PillowConverter(str(source), str(tmp_path), "png", output_type)
    (output,) = converter.convert()

    with Image.open(output) as image:
        assert image.size == (32, 8)
        gray = image.convert("L")
        values = [gray.getpixel((x, 4)) for x in (4, 12, 20, 28)]
    assert values == pytest.approx([0, 1, 128, 255], abs=3)


def test_16_bit_grayscale_png_to_pdf(tmp_path):
    source = tmp_path / "gray16.png"
    _save_16_bit_grayscale_bands(source)

    converter = PillowConverter(str(source), str(tmp_path), "png", "pdf")
    (output,) = converter.convert()

    assert Path(output).read_bytes()[:5] == b"%PDF-"


@pytest.mark.parametrize("output_type", ["png", "tiff"])
def test_16_bit_grayscale_png_keeps_16_bit_output(tmp_path, output_type):
    source = tmp_path / "gray16.png"
    _save_16_bit_grayscale_bands(source)
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    converter = PillowConverter(str(source), str(output_dir), "png", output_type)
    (output,) = converter.convert()

    with Image.open(output) as image:
        assert image.mode == "I;16"
        assert [image.getpixel((x, 4)) for x in (4, 12, 20, 28)] == [0, 256, 32_768, 65_535]


def _save_16_bit_grayscale_transparent_bands(path):
    # Band 1 (32768) is the tRNS key; band 2 (32769) scales to the same 8-bit gray (128)
    # but must stay opaque.
    image = Image.new("I;16", (32, 8))
    image.putdata([[0, 32_768, 32_769, 65_535][x // 8] for _ in range(8) for x in range(32)])
    image.save(path, transparency=32_768)


@pytest.mark.parametrize("output_type", ["webp", "avif", "jxl", "qoi", "dds", "blp"])
def test_16_bit_grayscale_png_preserves_transparency_mask(tmp_path, output_type):
    source = tmp_path / "gray16_trns.png"
    _save_16_bit_grayscale_transparent_bands(source)

    converter = PillowConverter(str(source), str(tmp_path), "png", output_type)
    (output,) = converter.convert()

    with Image.open(output) as image:
        assert image.size == (32, 8)
        rgba = image.convert("RGBA")
        pixels = [rgba.getpixel((x, 4)) for x in (4, 12, 20, 28)]

    assert [px[3] for px in pixels] == pytest.approx([255, 0, 255, 255], abs=3)
    assert [pixels[i][0] for i in (0, 2, 3)] == pytest.approx([0, 128, 255], abs=3)


def test_16_bit_transparency_across_strips(tmp_path):
    source = tmp_path / "strips.png"
    image = Image.new("I;16", (16, 131), 32_769)
    for y in range(image.height):
        image.putpixel((y % image.width, y), 32_768)
    image.save(source, transparency=32_768)

    (output,) = PillowConverter(str(source), str(tmp_path), "png", "qoi").convert()

    with Image.open(output) as result:
        assert result.getchannel("A").tobytes() == bytes(
            0 if x == y % image.width else 255
            for y in range(image.height) for x in range(image.width)
        )


@pytest.mark.parametrize("output_type", ["jpeg", "bmp"])
def test_16_bit_grayscale_png_composites_transparency_for_opaque_formats(tmp_path, output_type):
    source = tmp_path / "gray16_trns.png"
    _save_16_bit_grayscale_transparent_bands(source)

    converter = PillowConverter(str(source), str(tmp_path), "png", output_type)
    (output,) = converter.convert()

    with Image.open(output) as image:
        assert image.size == (32, 8)
        gray = image.convert("L")
        values = [gray.getpixel((x, 4)) for x in (4, 12, 20, 28)]

    assert values == pytest.approx([0, 255, 128, 255], abs=3)
