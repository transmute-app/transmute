from io import BytesIO
from pathlib import Path

import pytest
from defusedxml import ElementTree
from PIL import Image, ImageDraw

from converters import PillowConverter, RasterToSVGConverter
from converters import raster_to_svg_convert as tracing
from registry import registry

SAMPLES = Path(__file__).resolve().parents[3] / "assets" / "samples"
requires_tracer = pytest.mark.skipif(not RasterToSVGConverter.can_register(), reason="needs vtracer")


def _convert(source, output_dir):
    fmt = source.suffix[1:]
    converter = registry.get_converter_for_conversion(fmt, "svg")
    assert converter is RasterToSVGConverter
    [output] = converter(str(source), str(output_dir), fmt, "svg").convert()
    assert Path(output).name == source.with_suffix(".svg").name
    return Path(output).read_bytes()


def _render(svg):
    cairosvg = pytest.importorskip("cairosvg", exc_type=ImportError)
    return Image.open(BytesIO(cairosvg.svg2png(bytestring=svg))).convert("RGBA")


def test_only_intended_routes(tmp_path, monkeypatch):
    for fmt in ("png", "jpeg", "webp", "bmp", "tiff", "gif", "JPG", "tif"):
        assert RasterToSVGConverter.get_formats_compatible_with(fmt) == {"svg"}
        assert RasterToSVGConverter("file", str(tmp_path), fmt, "svg").can_convert()
    assert not RasterToSVGConverter.get_formats_compatible_with("avif")
    assert not RasterToSVGConverter("file", str(tmp_path), "avif", "svg").can_convert()
    assert not RasterToSVGConverter("file", str(tmp_path), "png", "jpeg").can_convert()
    assert registry.get_converter_for_conversion("avif", "svg") is None
    assert registry.get_converter_for_conversion("png", "jpeg") is PillowConverter
    assert registry.get_converter_for_conversion("svg", "png") is PillowConverter
    monkeypatch.setattr(tracing, "tracing_available", lambda: False)
    assert not RasterToSVGConverter.can_register()


@requires_tracer
def test_transparent_logo_is_standalone_vector_art(tmp_path):
    svg = _convert(SAMPLES / "png-transparent.png", tmp_path)
    root = ElementTree.fromstring(svg)
    assert root.get("viewBox") == "0 0 240 120"
    assert root.findall(".//{*}path")
    assert not root.findall(".//{*}image")
    image = _render(svg)
    assert image.size == (240, 120)
    assert image.getpixel((10, 10))[3] == image.getpixel((60, 60))[3] == 0
    assert image.getpixel((30, 60)) == (21, 101, 192, 255)
    assert image.getpixel((170, 60)) == (230, 92, 20, 255)


@requires_tracer
def test_alpha_inside_opaque_canvas(tmp_path):
    source = tmp_path / "holes.png"
    image = Image.new("RGBA", (160, 80), "blue")
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 10, 60, 70), fill=(0, 0, 255, 0))
    draw.rectangle((90, 10, 140, 70), fill=(0, 0, 255, 128))
    image.save(source)
    rendered = _render(_convert(source, tmp_path))
    assert rendered.getpixel((10, 40)) == (0, 0, 255, 255)
    assert rendered.getpixel((40, 40))[3] == 0
    assert rendered.getpixel((110, 40))[3] == pytest.approx(128, abs=2)


@requires_tracer
@pytest.mark.parametrize("ext", ["gif", "webp", "tiff", "png"])
def test_only_first_frame_or_page(tmp_path, ext):
    source = tmp_path / f"frames.{ext}"
    frames = [Image.new("RGB", (64, 40), color) for color in ("red", "blue")]
    if ext == "png":
        Image.new("RGB", (64, 40), "black").save(source, save_all=True, default_image=True, append_images=frames)
    else:
        frames[0].save(source, save_all=True, append_images=frames[1:], lossless=True)
    assert _render(_convert(source, tmp_path)).getpixel((32, 20)) == (255, 0, 0, 255)


@requires_tracer
def test_photo_bounds_path_count_without_changing_canvas(tmp_path):
    source = SAMPLES / "jpeg.jpeg"
    root = ElementTree.fromstring(_convert(source, tmp_path))
    with Image.open(source) as photo:
        assert (int(root.get("width")), int(root.get("height"))) == photo.size
    assert 0 < len(root.findall(".//{*}path")) <= 5000


@requires_tracer
def test_16_bit_png_preserves_transparency_before_scaling(tmp_path):
    source = tmp_path / "gray.png"
    image = Image.new("I;16", (80, 40), 32769)
    image.paste(Image.new("I;16", (40, 40), 32768), (0, 0))
    image.save(source, transparency=32768)
    rendered = _render(_convert(source, tmp_path))
    assert rendered.getpixel((20, 20))[3] == 0
    assert rendered.getpixel((60, 20)) == (128, 128, 128, 255)


@requires_tracer
def test_oriented_jpeg(tmp_path):
    path = tmp_path / "rotated.jpg"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (80, 40), "green").save(path, exif=exif)
    assert _render(_convert(path, tmp_path)).size == (40, 80)


@requires_tracer
def test_invalid_empty_and_complex_images_leave_no_svg(tmp_path, monkeypatch):
    source = tmp_path / "input.png"
    source.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="Could not read"):
        _convert(source, tmp_path)
    Image.new("RGBA", (40, 20)).save(source)
    with pytest.raises(ValueError, match="fully transparent"):
        _convert(source, tmp_path)
    Image.new("RGB", (40, 20), "red").save(source)
    monkeypatch.setattr(tracing, "trace_rgba", lambda *args, **kwargs: "<path/>" * 5001)
    with pytest.raises(ValueError, match="Too many SVG paths"):
        _convert(source, tmp_path)
    assert not list(tmp_path.glob("*.svg"))
