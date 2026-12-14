"""Bounded decoding shared by Telegram sticker exports."""

import io
import json
import math
from pathlib import Path
import shutil
import subprocess  # nosec B404
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from PIL import Image, ImageOps

from .ffmpeg_convert import FFmpegConverter

VIDEO_FORMATS = {"mp4", "webm"}
STICKER_INPUTS = {"svg", "png", "webp", "gif"} | VIDEO_FORMATS
FPS = 60
MAX_SECONDS = 3
TOO_LONG = "Telegram stickers require a clip of 3 seconds or less. Shorten the source and try again."


def video_available() -> bool:
    return bool(shutil.which(FFmpegConverter.ffmpeg_path) and shutil.which(FFmpegConverter.ffprobe_path))


def supports_sticker_input(fmt: str, file_path: str | Path | None) -> bool:
    if fmt not in VIDEO_FORMATS:
        return fmt in STICKER_INPUTS
    if not video_available():
        return False
    # Share the registry's cached stream probe. If probing fails, retain
    # extension-based compatibility and let decoding report the error.
    streams = FFmpegConverter._probe_stream_availability(file_path) if file_path is not None else None
    return streams is None or streams[0]


def read_svg(path: Path) -> tuple[bytes, str | None]:
    """Only pass self-contained, static SVG to the native tools over stdin."""
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("Sticker SVG input must be at most 1 MiB.")
    data = path.read_bytes()
    try:
        root = ElementTree.fromstring(data, forbid_dtd=True)
    except (ParseError, ValueError) as exc:
        raise ValueError("Invalid SVG or disallowed XML declaration.") from exc
    if root.tag.split("}")[-1] != "svg":
        raise ValueError("Expected an SVG document.")
    # librsvg can rasterize some features that the TGS encoder silently drops.
    unsupported = None
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag in {"animate", "animateMotion", "animateTransform", "set", "script", "foreignObject", "image"}:
            raise ValueError(f"Sticker input does not support SVG element '{tag}'. Use a static, self-contained SVG.")
        if tag not in {"svg", "g", "path", "circle", "ellipse", "rect", "line", "polygon",
                       "polyline", "title", "desc", "metadata", "defs"}:
            unsupported = unsupported or tag
        for key, value in el.attrib.items():
            name = key.split("}")[-1].lower()
            if name.startswith("on") or name in {"href", "base"}:
                raise ValueError("SVG links and scripts are unsupported for stickers.")
            if name in {"style", "mask", "clip-path", "filter", "marker-start", "marker-mid", "marker-end"} or "url(" in value.lower():
                unsupported = unsupported or name
    return data, unsupported


def _canvas(image: Image.Image, size: int) -> Image.Image:
    scale = size / max(image.size)
    dims = tuple(max(1, round(n * scale)) for n in image.size)
    frame = image.convert("RGBA").resize(dims, Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size))
    canvas.paste(frame, ((size - frame.width) // 2, (size - frame.height) // 2))
    return canvas


def _image_ticks(image: Image.Image, size: int) -> list[Image.Image]:
    # Pillow composes partial frames and applies disposal during sequential seeks.
    # Keep references at 60 Hz so all simplification passes share the same timing.
    ticks = []
    elapsed = 0
    pixels = image.width * image.height
    if pixels > 24_000_000:
        raise ValueError("Sticker inputs must be at most 24 megapixels.")
    if not getattr(image, "is_animated", False):
        return [_canvas(ImageOps.exif_transpose(image), size)] * FPS
    for index in range(361):
        try:
            image.seek(index)
        except EOFError:
            break
        if index == 360 or pixels * (index + 1) > 300_000_000:
            raise ValueError("Too many frames or pixels for a sticker. Reduce the dimensions or frame rate.")
        image.load()  # WebP updates duration on load.
        elapsed += image.info.get("duration") or 100
        if elapsed > MAX_SECONDS * 1000:
            raise ValueError(TOO_LONG)
        count = round(elapsed * FPS / 1000) - len(ticks)
        if count > 0:
            ticks.extend([_canvas(image, size)] * count)
    if not ticks:
        raise ValueError("No visible frame duration in sticker input.")
    return ticks


def _video_ticks(path: Path, size: int, fps: int) -> list[Image.Image]:
    # Restrict probing and decoding to local video containers, even for renamed uploads.
    options = ["-v", "error", "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm"]
    probe = subprocess.run(  # nosec B603
        [FFmpegConverter.ffprobe_path, *options, "-select_streams", "V:0",
         "-show_entries", "format=duration:stream=codec_name,width,height,duration", "-of", "json", str(path)],
        capture_output=True, check=True, timeout=10,
    )
    info = json.loads(probe.stdout)
    if not info.get("streams"):
        raise ValueError("A sticker requires a video stream.")
    stream = info["streams"][0]
    duration = max(float(entry.get("duration", 0)) for entry in (stream, info.get("format", {})))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Could not determine the video duration.")
    if duration > MAX_SECONDS:
        raise ValueError(TOO_LONG)
    if stream["width"] * stream["height"] > 24_000_000:
        raise ValueError("Sticker inputs must be at most 24 megapixels.")
    # FFmpeg's native VP9 decoder drops the alpha plane.
    decoder = ["-c:v", "libvpx-vp9"] if stream["codec_name"] == "vp9" else []
    filters = (f"setpts=PTS-STARTPTS,fps={fps}:round=up,scale={size}:{size}:force_original_aspect_ratio=decrease,"
               f"format=rgba,pad={size}:{size}:(ow-iw)/2:(oh-ih)/2:color=black@0")
    raw = subprocess.run(  # nosec B603
        [FFmpegConverter.ffmpeg_path, *options, *decoder, "-i", str(path), "-map", "0:V:0",
         "-vf", filters, "-frames:v", str(MAX_SECONDS * fps + 1), "-f", "rawvideo", "-"],
        capture_output=True, check=True, timeout=30,
    ).stdout
    stride = size * size * 4
    if not raw or len(raw) % stride:
        raise ValueError("No complete video frames found.")
    if len(raw) > MAX_SECONDS * fps * stride:
        raise ValueError(TOO_LONG)
    # Share the bounded raw buffer with Pillow instead of copying up to 90 MiB.
    data = memoryview(raw)
    frames = [
        Image.frombuffer("RGBA", (size, size), data[i:i + stride], "raw", "RGBA", 0, 1)
        for i in range(0, len(raw), stride)
    ]
    return [frames[min(t * fps // FPS, len(frames) - 1)] for t in range(max(1, round(duration * FPS)))]


def decode_ticks(path: Path, fmt: str, *, size: int, fps: int) -> list[Image.Image]:
    try:
        if fmt in VIDEO_FORMATS:
            return _video_ticks(path, size, fps)
        if fmt == "svg":
            data, _ = read_svg(path)
            png = subprocess.run(  # nosec B603
                [shutil.which("rsvg-convert"), "-w", str(size), "-h", str(size), "-a"],
                input=data, capture_output=True, check=True, timeout=10,
            ).stdout
            with Image.open(io.BytesIO(png), formats=["PNG"]) as image:
                return _image_ticks(image, size)
        with Image.open(path, formats=[fmt.upper()]) as image:
            return _image_ticks(image, size)
    except (OSError, subprocess.SubprocessError, Image.DecompressionBombError) as exc:
        raise ValueError("Could not decode this sticker. Check the file type and dimensions.") from exc
