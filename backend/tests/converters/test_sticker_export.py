"""Sticker export contracts. Native integration tests run when tools are installed."""

import gzip
import json
from pathlib import Path
import subprocess

import pytest
from PIL import Image, ImageDraw
from rlottie_python import LottieAnimation

from converters import FFmpegConverter, TGSConverter, TGSExportConverter, TelegramWebMConverter
from converters import tgs_export_convert as tgs
from converters.sticker_media import decode_ticks, read_svg, video_available
from registry import registry

requires_tgs = pytest.mark.skipif(not TGSExportConverter.can_register(), reason="needs svg2lottie and vtracer")
requires_video = pytest.mark.skipif(not video_available(), reason="needs ffmpeg and ffprobe")


def _animation(path, delays):
    frames = []
    for x in (8, 72):
        frame = Image.new("RGBA", (128, 96))
        ImageDraw.Draw(frame).ellipse((x, 32, x + 32, 64), fill="red")
        frames.append(frame)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=delays, loop=0,
                   lossless=True, disposal=2)


def _convert(path, target="tgs"):
    cls = registry.get_converter_for_conversion(path.suffix[1:], target)
    assert cls is not None
    converter = cls(str(path), str(path.parent / "out"), path.suffix[1:], target)
    assert converter.can_convert()
    [output] = converter.convert()
    return Path(output)


def _document(output):
    assert output.suffix == ".tgs"
    assert 0 < output.stat().st_size <= 65536
    doc = json.loads(gzip.decompress(output.read_bytes()))
    assert (doc["tgs"], doc["w"], doc["h"], doc["fr"], doc["ip"]) == (1, 512, 512, 60, 0)
    assert 0 < doc["op"] <= 180
    assert not doc["assets"]
    assert doc["layers"] and all(layer["ty"] == 4 for layer in doc["layers"])
    return doc


def test_registration_is_directional(monkeypatch):
    assert registry.get_converter_for_conversion("tgs", "json") is TGSConverter
    if FFmpegConverter.can_register():
        assert registry.get_converter_for_conversion("mp4", "webm") is FFmpegConverter
    monkeypatch.setattr("converters.sticker_media.video_available", lambda: False)
    assert TGSExportConverter.get_formats_compatible_with("mp4") == set()
    assert TGSExportConverter.get_formats_compatible_with("tgs") == set()
    assert TGSExportConverter.get_formats_compatible_with("gif") == {"tgs"}
    monkeypatch.setattr(tgs.shutil, "which", lambda name: None)
    assert not TGSExportConverter.can_register()
    assert not TelegramWebMConverter.can_register()


@pytest.mark.parametrize("converter", [TGSExportConverter, TelegramWebMConverter])
@pytest.mark.parametrize("streams,expected", [((False, True), False), ((True, False), True), (None, True)])
def test_sticker_choices_follow_stream_probe(monkeypatch, converter, streams, expected):
    monkeypatch.setattr("converters.sticker_media.video_available", lambda: True)
    monkeypatch.setattr(FFmpegConverter, "_probe_stream_availability", lambda path: streams)
    assert bool(converter.get_formats_compatible_with("mp4", file_path="upload.mp4")) is expected


@pytest.mark.parametrize("ext", ["gif", "webp"])
def test_duration_before_sampling(tmp_path, ext):
    path = tmp_path / f"input.{ext}"
    _animation(path, [1500, 1500])
    assert len(decode_ticks(path, ext, size=64, fps=12)) == 180
    _animation(path, [1500, 1510])
    with pytest.raises(ValueError, match="3 seconds or less"):
        decode_ticks(path, ext, size=64, fps=12)


@pytest.mark.parametrize("body", [
    '<image href="file:///tmp/file.png"/>', '<use href="#copy"/>', '<animate attributeName="x"/>',
    '<script/>', '<rect onclick="run()"/>',
])
def test_svg_rejects_external_or_active_content(tmp_path, body):
    svg = tmp_path / "input.svg"
    svg.write_text(f'<svg xmlns="http://www.w3.org/2000/svg">{body}</svg>')
    with pytest.raises(ValueError):
        read_svg(svg)


@pytest.mark.parametrize("source", [
    '<svg><path></svg>',
    '<!DOCTYPE svg [<!ENTITY a "hello">]><svg>&a;</svg>',
])
def test_svg_rejects_malformed_xml_and_doctype(tmp_path, source):
    path = tmp_path / "input.svg"
    path.write_text(source)
    with pytest.raises(ValueError, match="Invalid SVG"):
        read_svg(path)


def test_tracing_retries_without_shortening(monkeypatch):
    ticks = [Image.new("RGBA", (4, 4), "blue")] * 180
    calls = []

    def attempt(frames, size, colors, step, tolerance):
        assert frames is ticks
        calls.append((size, colors, step))
        if len(calls) < 3:
            raise tgs.TGSExportError("too large")
        return b"ok"

    monkeypatch.setattr(tgs, "_trace", attempt)
    assert tgs._raster_tgs(ticks) == b"ok"
    assert calls[0][0] > calls[-1][0]
    assert calls[0][2] < calls[-1][2]


def test_size_limit_is_enforced_on_compressed_bytes(monkeypatch):
    monkeypatch.setattr(tgs, "_MAX_BYTES", 1)
    with pytest.raises(tgs.TGSExportError, match="64 KiB"):
        tgs._pack([{"ty": 4}], 60)


@requires_tgs
@pytest.mark.parametrize("ext", ["gif", "webp"])
def test_composited_animation_preserves_timing_and_has_no_ghosts(tmp_path, ext):
    path = tmp_path / f"input.{ext}"
    _animation(path, [300, 1700])
    output = _convert(path)
    doc = _document(output)
    assert doc["op"] == 120
    assert [(layer["ip"], layer["op"]) for layer in doc["layers"]] == [(0, 18), (18, 120)]
    with LottieAnimation.from_tgs(str(output)) as anim:
        for tick in (0, 17, 18, 119):
            frame = anim.render_pillow_frame(tick, width=512, height=512)
            assert frame.getpixel((96, 256))[3] == (255 if tick < 18 else 0)
            assert frame.getpixel((352, 256))[3] == (0 if tick < 18 else 255)


@requires_tgs
def test_svg_direct_and_unsupported_effect(tmp_path):
    svg = tmp_path / "input.svg"
    template = '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="40">{}</svg>'
    svg.write_text(template.format('<circle cx="40" cy="20" r="15" fill="red"/>'))
    doc = _document(_convert(svg))
    assert doc["op"] == 60
    assert doc["layers"][0]["shapes"][0]["ty"] == "sh"
    svg.write_text(template.format('<mask id="m"/><circle mask="url(#m)" r="20"/>'))
    with pytest.raises(tgs.TGSExportError, match="mask"):
        _convert(svg)


@requires_tgs
@requires_video
def test_translucent_png_explicit_fallback(tmp_path):
    path = tmp_path / "source.png"
    Image.new("RGBA", (80, 40), (0, 255, 0, 128)).save(path)
    with pytest.raises(tgs.TGSExportError, match="partial transparency.*Telegram WebM"):
        _convert(path)
    assert path.exists() and not list((tmp_path / "out").iterdir())
    output = _convert(path, "telegram-webm")
    assert output.suffix == ".webm" and output.stat().st_size <= 256 * 1024
    info = json.loads(subprocess.check_output([
        FFmpegConverter.ffprobe_path, "-v", "error", "-show_streams", "-show_format", "-of", "json", output,
    ]))
    [stream] = info["streams"]
    assert stream["codec_name"] == "vp9"
    assert stream["width"] == stream["height"] == 512
    assert stream["r_frame_rate"] == "30/1"
    assert float(info["format"]["duration"]) == 1
    frame = decode_ticks(output, "webm", size=128, fps=12)[0]
    assert frame.getpixel((0, 0))[3] == 0
    assert 120 <= frame.getpixel((64, 64))[3] <= 136


@requires_video
@pytest.mark.parametrize("ext,codec", [("mp4", "mpeg4"), ("webm", "libvpx-vp9")])
def test_video_stickers(tmp_path, ext, codec):
    path = tmp_path / f"source.{ext}"
    subprocess.run([FFmpegConverter.ffmpeg_path, "-v", "error", "-f", "lavfi", "-i",
                    "color=red:s=96x64:d=1:r=12", "-c:v", codec, path], check=True)
    if TGSExportConverter.can_register():
        assert _document(_convert(path))["op"] == 60
    assert _convert(path, "telegram-webm").suffix == ".webm"


def test_job_only_offers_alternative_for_eligible_failures():
    from api.routes.jobs import _serialize_job
    from converters.sticker_media import TOO_LONG

    job = dict(id="1", source_file_id="2", user_id="owner", status="failed", output_format="tgs")
    result = _serialize_job({**job, "error_message": "Too complex." + tgs.WEBM_HINT})
    assert result["fallback_format"] == "telegram-webm"
    assert result["error_message"] == "Too complex."
    assert "fallback_format" not in _serialize_job({**job, "error_message": TOO_LONG})
