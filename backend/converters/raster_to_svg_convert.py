"""Standalone, first-frame SVG tracing for raster artwork."""

from pathlib import Path

from lxml import etree
from PIL import Image, ImageOps

from core import media_type_aliases

from ._image import scale_grayscale_16
from ._trace import trace_rgba, tracing_available
from .converter_interface import ConverterInterface

# Bound the tracing work and the number of shapes a viewer has to render.
_MAX_EDGE = 1024
_MAX_PATHS = 5000
_SVG_NS = "http://www.w3.org/2000/svg"


def _paths(image: Image.Image, *, mask: bool = False, budget: int = _MAX_PATHS) -> list[etree._Element]:
    edge = max(image.size)
    svg = trace_rgba(
        image, max_colors=32 if mask else 64, filter_speckle=edge // 150,
        hierarchical="cutout" if mask or edge < 150 else "stacked",
        simplify=0.5, path_precision=2,
    )
    if svg.count("<path") > budget:
        raise ValueError("Too many SVG paths. Try a smaller image or simpler artwork.")
    paths = list(etree.fromstring(svg.encode()))
    if not paths:
        raise ValueError("No visible paths could be traced.")
    return paths


def _trace_image(image: Image.Image, size: tuple[int, int]) -> bytes:
    alpha = image.getchannel("A")
    histogram = alpha.histogram()
    if histogram[0] == image.width * image.height:
        raise ValueError("The first frame is fully transparent.")

    width, height = size
    svg = etree.Element(f"{{{_SVG_NS}}}svg", nsmap={None: _SVG_NS}, width=str(width), height=str(height),
                        viewBox=f"0 0 {width} {height}")
    drawing = etree.SubElement(svg, "g")
    if image.size != size:
        drawing.set("transform", f"scale({width / image.width} {height / image.height})")

    # VTracer samples the border to detect transparency. Include an invisible
    # rim so even a hole surrounded by opaque pixels is cut out of the paths.
    colors = drawing
    if histogram[0]:
        image = ImageOps.expand(image, 1)
        colors = etree.SubElement(drawing, "g", transform="translate(-1 -1)")
    colors.extend(_paths(image))

    # VTracer treats translucent fills as solid. Trace opacity separately as
    # non-overlapping white paths so both alpha and luminance masks work.
    if any(histogram[1:255]):
        opacity = _paths(alpha.convert("RGBA"), mask=True, budget=_MAX_PATHS - len(colors))
        defs = etree.Element("defs")
        svg.insert(0, defs)
        mask = etree.SubElement(defs, "mask", id="alpha", maskUnits="userSpaceOnUse",
                                x="0", y="0", width=str(alpha.width), height=str(alpha.height))
        for path in opacity:
            value = int(path.get("fill")[1:3], 16)
            if value:
                path.set("fill", "white")
                path.set("fill-opacity", f"{value / 255:.4f}")
                mask.append(path)
        if not len(mask):
            raise ValueError("No visible paths could be traced.")
        drawing.set("mask", "url(#alpha)")

    return etree.tostring(svg, encoding="utf-8", xml_declaration=True)


class RasterToSVGConverter(ConverterInterface):
    supported_input_formats = {"png", "jpeg", "webp", "bmp", "tiff", "gif"}
    supported_output_formats = {"svg"}

    @classmethod
    def can_register(cls) -> bool:
        return tracing_available()

    @classmethod
    def get_formats_compatible_with(cls, format_type: str) -> set[str]:
        fmt = media_type_aliases.get(format_type.lower(), format_type.lower())
        return cls.supported_output_formats.copy() if fmt in cls.supported_input_formats else set()

    def can_convert(self) -> bool:
        return self.output_type in self.get_formats_compatible_with(self.input_type)

    def convert(self, overwrite: bool = True, quality: str | None = None) -> list[str]:
        if not self.can_convert() or not self.can_register():
            raise ValueError("SVG tracing requires a supported raster image and VTracer.")
        source = Path(self.input_file)
        output = Path(self.output_dir) / f"{source.stem}.svg"
        if not overwrite and output.exists():
            return [str(output)]
        try:
            with Image.open(source, formats=[self.input_type.upper()]) as image:
                if image.info.get("default_image"):  # APNG poster precedes the animation.
                    image.seek(1)
                ImageOps.exif_transpose(image, in_place=True)
                size = image.size
                if image.mode.startswith("I;16"):
                    image = scale_grayscale_16(image)
                image.thumbnail((_MAX_EDGE, _MAX_EDGE), Image.Resampling.LANCZOS)
                frame = image.convert("RGBA")
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError("Could not read the first frame of this image.") from exc
        output.write_bytes(_trace_image(frame, size))
        return [str(output)]
