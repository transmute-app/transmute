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


def test_16bit_grayscale_png_converts_to_jpeg(tmp_path):
    """16-bit grayscale PNG must down-convert to 8-bit JPEG (issue #395).

    Pillow's JPEG encoder rejects mode I;16 ("cannot write mode I;16 as JPEG"),
    so the converter down-converts high-bit-depth grayscale to 8-bit L for
    formats that cannot write it, preserving dimensions and tonal range.
    """
    source = tmp_path / "depth.png"
    with Image.new("I;16", (5, 3), 32000) as image:
        image.save(source)

    converter = PillowConverter(str(source), str(tmp_path), "png", "jpeg")
    (output,) = converter.convert()

    with Image.open(output) as image:
        assert image.format == "JPEG"
        assert image.mode == "L"
        assert image.size == (5, 3)


def test_16bit_grayscale_png_preserves_depth_for_lossless_output(tmp_path):
    """The I;16 -> L down-conversion must not regress lossless 16-bit output.

    PNG keeps full 16-bit depth; only formats that reject high-bit-depth
    grayscale are down-converted.
    """
    source = tmp_path / "depth.png"
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    with Image.new("I;16", (5, 3), 32000) as image:
        image.save(source)

    converter = PillowConverter(str(source), str(out_dir), "png", "png")
    (output,) = converter.convert()

    with Image.open(output) as image:
        assert image.format == "PNG"
        assert image.mode == "I;16"
        assert image.size == (5, 3)
