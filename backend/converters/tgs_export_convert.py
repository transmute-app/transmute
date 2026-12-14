"""Experimental vector-only Telegram sticker export."""

import gzip
import importlib.util
import json
import math
from pathlib import Path
import shutil
import subprocess  # nosec B404
from uuid import uuid4

from PIL import Image, ImageFilter

from .converter_interface import ConverterInterface
from .sticker_media import FPS, STICKER_INPUTS, decode_ticks, read_svg, supports_sticker_input

_MAX_BYTES = 64 * 1024
WEBM_HINT = " Try Telegram WebM instead."
# Trace size, palette, ticks per drawing, curve simplification tolerance.
_PROFILES = ((256, 32, 5, 1.0), (192, 16, 8, 1.5), (128, 8, 10, 2.0),
             (128, 8, 15, 2.0), (96, 4, 15, 2.5))


class TGSExportError(ValueError):
    """A readable source cannot be represented by this TGS exporter."""


def _fit_path(path: dict, inset: float, traced: bool) -> None:
    # The encoder has already applied SVG transforms. Limiting each Bezier
    # control point keeps the complete curve inside the canvas. Trace smoothing
    # can overshoot an edge, so shorten those handles on raster inputs.
    for index, vertex in enumerate(path["v"]):
        for axis, coord in enumerate(vertex):
            coord = round(coord, 2)
            if not inset <= coord <= 512 - inset:
                raise TGSExportError("The artwork extends outside the sticker canvas.")
            vertex[axis] = coord
            for handles in (path["i"], path["o"]):
                delta = round(handles[index][axis], 2)
                if not math.isfinite(delta):
                    raise TGSExportError("Invalid vector coordinates.")
                if not inset <= coord + delta <= 512 - inset:
                    if not traced:
                        raise TGSExportError("A curve extends outside the sticker canvas.")
                    delta = round(max(inset - coord, min(delta, 512 - inset - coord)), 2)
                handles[index][axis] = delta


def _svg_layers(svg: bytes, duration: int, *, traced: bool = False) -> list[dict]:
    try:
        result = subprocess.run(  # nosec B603
            [shutil.which("svg2lottie"), "-", "--tgs", "--width", "512", "--height", "512",
             "--padding", "8", "--fps", str(FPS), "--duration-frames", str(duration), "-o", "-"],
            input=svg, capture_output=True, timeout=10, check=True,
        )
        doc = json.loads(gzip.decompress(result.stdout))
    except (subprocess.CalledProcessError, OSError, ValueError) as exc:
        raise TGSExportError("The artwork is empty or too complex to convert into vector paths.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("TGS vector conversion timed out. Try simpler artwork.") from exc
    if not doc.get("layers") or doc.get("assets"):
        raise TGSExportError("TGS requires visible vector artwork.")
    for layer in doc["layers"]:
        if layer["ty"] != 4 or layer.get("masksProperties") or layer.get("ef") or layer.get("ddd"):
            raise TGSExportError("TGS only supports simple vector layers.")
        inset = max((s["w"]["k"] / 2 for s in layer["shapes"] if s["ty"] == "st"), default=0)
        for shape in layer["shapes"]:
            if shape["ty"] not in {"sh", "fl", "st"}:
                raise TGSExportError("Unsupported vector effect in TGS.")
            if shape["ty"] == "sh":
                _fit_path(shape["ks"]["k"], inset, traced)
    return doc["layers"]


def _pack(layers: list[dict], duration: int) -> bytes:
    if not layers:
        raise TGSExportError("The sticker has no visible shapes.")
    doc = {"tgs": 1, "v": "5.5.2", "fr": FPS, "ip": 0, "op": duration, "w": 512, "h": 512,
           "ddd": 0, "assets": [], "layers": layers}
    payload = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    raw = gzip.compress(payload, mtime=0, compresslevel=9)
    if len(raw) > _MAX_BYTES:
        raise TGSExportError("The simplified animation still exceeds the 64 KiB TGS limit.")
    return raw


def _drawings(ticks: list[Image.Image], step: int):
    # Keep variable frame delays exact whenever all drawings fit this pass.
    if len({id(frame) for frame in ticks}) <= math.ceil(len(ticks) / step):
        step = 1
    start = 0
    for tick in range(step, len(ticks), step):
        if ticks[tick] is not ticks[start]:
            yield start, tick, ticks[start]
            start = tick
    yield start, len(ticks), ticks[start]


def _trace(ticks: list[Image.Image], size: int, colors: int, step: int, tolerance: float) -> bytes:
    import vtracer

    tracer = vtracer.Config(max_colors=colors, filter_speckle=2, path_precision=1, simplify=tolerance)
    layers = []
    for start, end, frame in _drawings(ticks, step):
        if not frame.getbbox():
            continue  # Keep intentional empty frames at their original times.
        image = frame.resize((size, size), Image.Resampling.LANCZOS)
        image.putalpha(image.getchannel("A").point(lambda value: 255 if value >= 128 else 0))
        try:
            svg = tracer.convert_pixels(image.tobytes(), size, size)
        except (RuntimeError, ValueError) as exc:
            raise TGSExportError("Could not trace this drawing as vector paths.") from exc
        drawing = _svg_layers(svg.encode(), len(ticks), traced=True)
        # Keep each drawing on one layer. Reverse-order Lottie groups preserve
        # the stacking order of the paths emitted by svg2lottie.
        layer = drawing[0]
        layer["shapes"] = [{"ty": "gr", "it": part["shapes"]} for part in drawing]
        layer.update(ind=len(layers) + 1, ip=start, op=end)
        # rlottie includes the out-point. A hold key prevents a one-tick ghost
        # from the previous drawing at every transition.
        if end < len(ticks):
            layer["ks"]["o"] = {"a": 1, "k": [
                {"t": start, "s": [100], "h": 1}, {"t": end, "s": [0], "h": 1},
            ]}
        layers.append(layer)
    return _pack(layers, len(ticks))


def _raster_tgs(ticks: list[Image.Image]) -> bytes:
    # Tracing treats translucent fills as opaque. Allow antialiased edges, but
    # refuse to silently flatten substantial translucent areas.
    previous = None
    for frame in ticks:
        if frame is not previous:
            alpha = frame.getchannel("A")
            partial = alpha.point(lambda a: 255 if 0 < a < 240 else 0)
            if partial.getbbox() and partial.filter(ImageFilter.MinFilter(5)).getbbox():
                raise TGSExportError("TGS tracing cannot preserve this much partial transparency.")
            previous = frame
    for profile in _PROFILES[:-1]:
        try:
            return _trace(ticks, *profile)
        except TGSExportError:
            continue
    return _trace(ticks, *_PROFILES[-1])


class TGSExportConverter(ConverterInterface):
    supported_input_formats = STICKER_INPUTS
    supported_output_formats = {"tgs"}

    @classmethod
    def can_register(cls) -> bool:
        return bool(shutil.which("svg2lottie") and importlib.util.find_spec("vtracer"))

    @classmethod
    def get_formats_compatible_with(cls, format_type: str, file_path: str | Path | None = None) -> set:
        if not supports_sticker_input(format_type.lower(), file_path):
            return set()
        return cls.supported_output_formats.copy()

    def can_convert(self) -> bool:
        return self.output_type in self.get_formats_compatible_with(self.input_type)

    def convert(self, overwrite: bool = True, quality: str | None = None) -> list[str]:
        if not self.can_convert() or not self.can_register():
            raise ValueError("TGS export requires svg2lottie and vtracer, plus FFmpeg for video.")
        path = Path(self.input_file)
        try:
            if self.input_type == "svg":
                svg, unsupported = read_svg(path)
                if unsupported:
                    raise TGSExportError(f"Simple static SVG shapes are required. Unsupported feature '{unsupported}'.")
                raw = _pack(_svg_layers(svg, FPS), FPS)
            else:
                raw = _raster_tgs(decode_ticks(path, self.input_type, size=256, fps=12))
        except TGSExportError as exc:
            from .telegram_webm_convert import TelegramWebMConverter

            if TelegramWebMConverter.can_register() and TelegramWebMConverter.get_formats_compatible_with(self.input_type):
                raise TGSExportError(f"{exc}{WEBM_HINT}") from exc
            raise
        output = Path(self.output_dir) / f"{uuid4().hex}.tgs"
        output.write_bytes(raw)
        return [str(output)]
