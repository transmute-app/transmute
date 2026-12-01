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
