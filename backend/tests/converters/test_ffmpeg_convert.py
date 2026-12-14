"""Tests for FFmpegConverter command construction.

These mirror the other converter unit tests: ``subprocess.run`` is mocked so
the FFmpeg binary is not required, and assertions are made against the command
FFmpegConverter builds.
"""

import subprocess
from pathlib import Path

import pytest
from PIL import Image

from converters.ffmpeg_convert import FFmpegConverter
from core.settings import Settings


def _fake_run_capturing(calls):
    """Return a ``subprocess.run`` replacement that records each command.

    The returned result has empty ``stdout``/``stderr`` so the ffprobe-based
    timeout estimation falls back gracefully and ``convert`` succeeds.
    """

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)

        class Result:
            stdout = ""
            stderr = ""

        return Result()

    return fake_run


def _vf_value(cmd):
    """Return the value passed to the (single) -vf argument, or None."""
    return cmd[cmd.index('-vf') + 1] if '-vf' in cmd else None


def test_gif_to_mp4_pads_odd_dimensions_to_even(monkeypatch, safe_path_test_settings):
    """GIF -> MP4 must pad to even dimensions so libx264/yuv420p can encode.

    libx264 with yuv420p requires both dimensions to be even and aborts with
    "height not divisible by 2" otherwise. GIFs commonly have odd dimensions,
    so the converter pads up to the next even size.
    """
    input_file = safe_path_test_settings.upload_dir / f"{'a' * 32}.gif"
    input_file.write_bytes(b"GIF89a fixture")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="gif",
        output_type="mp4",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert '-r' not in ffmpeg_cmd
    assert '-pix_fmt' in ffmpeg_cmd
    assert ffmpeg_cmd[ffmpeg_cmd.index('-pix_fmt') + 1] == 'yuv420p'
    assert _vf_value(ffmpeg_cmd) == 'pad=ceil(iw/2)*2:ceil(ih/2)*2'


def test_mp4_to_apng_keeps_scale_filter_without_padding(monkeypatch, safe_path_test_settings):
    """Animated-image output keeps its single -vf chain and is not padded.

    APNG natively supports transparency, so it is not forced to yuv420p and
    must not receive the even-dimension pad. This also guards that the scale
    filter and the pad filter never collide into two -vf arguments (FFmpeg
    honours only the last).
    """
    input_file = safe_path_test_settings.upload_dir / f"{'b' * 32}.mp4"
    input_file.write_bytes(b"\x00\x00\x00\x18ftypmp42")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="mp4",
        output_type="apng",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert ffmpeg_cmd.count('-vf') == 1
    assert _vf_value(ffmpeg_cmd) == 'fps=10,scale=320:-1:flags=lanczos'
    assert '-pix_fmt' not in ffmpeg_cmd


def test_video_to_audio_has_no_padding_filter(monkeypatch, safe_path_test_settings):
    """Audio-only output strips video and adds no even-dimension pad filter."""
    input_file = safe_path_test_settings.upload_dir / f"{'c' * 32}.mp4"
    input_file.write_bytes(b"\x00\x00\x00\x18ftypmp42")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="mp4",
        output_type="mp3",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert '-vn' in ffmpeg_cmd
    assert _vf_value(ffmpeg_cmd) is None


def _convert_and_capture(monkeypatch, safe_path_test_settings, input_type, output_type, quality=None):
    input_file = safe_path_test_settings.upload_dir / f"{'d' * 32}.{input_type}"
    input_file.write_bytes(b"\x00\x00\x00\x14ftypqt  ")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type=input_type,
        output_type=output_type,
    )
    converter.convert(quality=quality)
    return calls[-1]


@pytest.mark.parametrize(("input_type", "width", "height", "oversized"), [
    ("gif", 501, 403, False),
    ("webp", 4275, 2451, True),
    ("mp4", 1080, 4095, True),
    ("mp4", 4094, 2160, False),
])
def test_mpeg_output_limits(monkeypatch, safe_path_test_settings, input_type, width, height, oversized):
    monkeypatch.setattr(
        FFmpegConverter, "get_media_probe_data",
        lambda self: {"streams": [_video_stream(width=width, height=height)]},
    )
    cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, input_type, "mpeg")

    if input_type == "gif":
        assert cmd[cmd.index("-r") + 1] == "25"
    else:
        assert "-r" not in cmd
    assert cmd.count("-vf") == 1
    assert _vf_value(cmd) == (
        "scale='min(4094,iw)':'min(4094,ih)':force_original_aspect_ratio=decrease,"
        "pad=ceil(iw/2)*2:ceil(ih/2)*2"
    )
    assert ("-bufsize:v" in cmd) == oversized
    assert ("-maxrate:v" in cmd) == oversized


@pytest.fixture
def ffmpeg_env(monkeypatch, tmp_path):
    monkeypatch.delenv("TRANSMUTE_FFMPEG_ACCEL", raising=False)
    monkeypatch.delenv("TRANSMUTE_FFMPEG_VAAPI_DEVICE", raising=False)
    monkeypatch.setattr(
        "converters.ffmpeg_convert.get_settings",
        lambda: Settings(_env_file=None, data_dir=tmp_path),
    )


HW_H264_OUTPUTS = ["mp4", "mov", "m4v", "mkv", "avi", "ts", "3gp", "f4v", "flv", "mts", "m2ts", "3g2"]


@pytest.mark.parametrize("output_type", HW_H264_OUTPUTS)
@pytest.mark.parametrize(("quality", "cq"), [(None, "23"), ("high", "18"), ("medium", "23"), ("low", "28")])
def test_nvidia_h264_encoder(monkeypatch, safe_path_test_settings, ffmpeg_env, output_type, quality, cq):
    monkeypatch.setenv("TRANSMUTE_FFMPEG_ACCEL", "nvidia")
    cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, "wmv", output_type, quality)

    assert cmd.count('-c:v') == 1
    assert cmd.index('-i') < cmd.index('-c:v') < len(cmd) - 1
    for flag, value in [('-c:v', 'h264_nvenc'), ('-rc', 'vbr'), ('-cq', cq), ('-b:v', '0')]:
        assert cmd[cmd.index(flag) + 1] == value
    assert '-crf' not in cmd
    assert '-q:v' not in cmd
    assert '-preset' not in cmd
    assert '-hwaccel' not in cmd
    assert _vf_value(cmd) == 'pad=ceil(iw/2)*2:ceil(ih/2)*2'
    if output_type in {'3gp', '3g2'}:
        assert cmd[cmd.index('-c:a') + 1] == 'aac'


@pytest.mark.parametrize("output_type", HW_H264_OUTPUTS)
@pytest.mark.parametrize(("quality", "q"), [(None, "23"), ("high", "18"), ("medium", "23"), ("low", "28")])
def test_qsv_h264_encoder(monkeypatch, safe_path_test_settings, ffmpeg_env, output_type, quality, q):
    monkeypatch.setenv("TRANSMUTE_FFMPEG_ACCEL", "qsv")
    cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, "wmv", output_type, quality)

    assert cmd.count('-c:v') == 1
    assert cmd.index('-i') < cmd.index('-c:v') < len(cmd) - 1
    assert cmd[cmd.index('-c:v') + 1] == 'h264_qsv'
    assert cmd[cmd.index('-global_quality') + 1] == q
    assert '-crf' not in cmd
    assert '-preset' not in cmd
    assert '-hwaccel' not in cmd
    # nv12 is h264_qsv's 8-bit input format; yuv420p is rejected with a
    # warning and silently swapped.
    assert cmd[cmd.index('-pix_fmt') + 1] == 'nv12'
    assert _vf_value(cmd) == 'pad=ceil(iw/2)*2:ceil(ih/2)*2'


@pytest.mark.parametrize("output_type", HW_H264_OUTPUTS)
@pytest.mark.parametrize(("quality", "q"), [(None, "23"), ("high", "18"), ("medium", "23"), ("low", "28")])
def test_vaapi_h264_encoder(monkeypatch, safe_path_test_settings, ffmpeg_env, output_type, quality, q):
    monkeypatch.setenv("TRANSMUTE_FFMPEG_ACCEL", "vaapi")
    cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, "wmv", output_type, quality)

    assert cmd.count('-c:v') == 1
    assert cmd.index('-i') < cmd.index('-c:v') < len(cmd) - 1
    assert cmd[cmd.index('-c:v') + 1] == 'h264_vaapi'
    assert cmd[cmd.index('-qp') + 1] == q
    assert '-crf' not in cmd
    assert '-preset' not in cmd
    assert '-hwaccel' not in cmd
    # VAAPI encoders only accept hardware surfaces: the device must be opened
    # before -i and software frames uploaded after the pad filter, with no
    # software -pix_fmt forcing yuv420p frames back over the upload.
    assert cmd.index('-vaapi_device') < cmd.index('-i')
    assert cmd[cmd.index('-vaapi_device') + 1] == '/dev/dri/renderD128'
    assert '-pix_fmt' not in cmd
    assert _vf_value(cmd) == 'pad=ceil(iw/2)*2:ceil(ih/2)*2,format=nv12,hwupload'


def test_vaapi_device_is_configurable(monkeypatch, safe_path_test_settings, ffmpeg_env):
    monkeypatch.setenv("TRANSMUTE_FFMPEG_ACCEL", "vaapi")
    monkeypatch.setenv("TRANSMUTE_FFMPEG_VAAPI_DEVICE", "/dev/dri/renderD129")
    cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, "wmv", "mp4", None)

    assert cmd[cmd.index('-vaapi_device') + 1] == '/dev/dri/renderD129'


@pytest.mark.parametrize("output_type", HW_H264_OUTPUTS)
def test_default_software_encoding(monkeypatch, safe_path_test_settings, ffmpeg_env, output_type):
    cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, "wmv", output_type, "high")

    assert 'h264_nvenc' not in cmd
    assert 'h264_qsv' not in cmd
    assert 'h264_vaapi' not in cmd
    if output_type == 'flv':
        assert cmd[cmd.index('-q:v') + 1] == '2'
    else:
        assert cmd[cmd.index('-crf') + 1] == '18'
        assert cmd[cmd.index('-preset') + 1] == 'slow'
    if output_type in {'3gp', '3g2', 'mts', 'm2ts'}:
        assert cmd[cmd.index('-c:v') + 1] == 'libx264'
    if output_type in {'3gp', '3g2'}:
        assert cmd[cmd.index('-c:a') + 1] == 'aac'


@pytest.mark.parametrize("output_type", ["mts", "m2ts"])
@pytest.mark.parametrize("accel", ["none", "nvidia"])
def test_m2ts_packet_mode_and_audio(monkeypatch, safe_path_test_settings, ffmpeg_env, output_type, accel):
    monkeypatch.setenv("TRANSMUTE_FFMPEG_ACCEL", accel)
    cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, "mkv", output_type)
    assert cmd[cmd.index('-mpegts_m2ts_mode') + 1] == '1'
    assert cmd[cmd.index('-c:a') + 1] == 'ac3'


@pytest.mark.parametrize("output_type", sorted(FFmpegConverter.supported_output_formats.difference(HW_H264_OUTPUTS)))
@pytest.mark.parametrize("accel", ["nvidia", "qsv", "vaapi"])
def test_other_outputs_keep_cpu_command(monkeypatch, safe_path_test_settings, ffmpeg_env, output_type, accel):
    cpu_cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, "mkv", output_type, "high")
    monkeypatch.setenv("TRANSMUTE_FFMPEG_ACCEL", accel)
    cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, "mkv", output_type, "high")

    assert cmd == cpu_cmd


@pytest.mark.parametrize("output_type", ["mp4", "mov", "m4v"])
def test_mp4_family_output_uses_fixed_video_track_timescale(
    monkeypatch, safe_path_test_settings, output_type
):
    """MP4/MOV outputs pin a 90 kHz video track timescale (issue #315).

    Without it FFmpeg derives the timescale from the source frame rate, and a
    VFR source with a long gap between frames overflows the 32-bit sample
    duration, failing the mux.
    """
    ffmpeg_cmd = _convert_and_capture(
        monkeypatch, safe_path_test_settings, "mkv", output_type
    )

    assert '-video_track_timescale' in ffmpeg_cmd
    assert ffmpeg_cmd[ffmpeg_cmd.index('-video_track_timescale') + 1] == '90000'


@pytest.mark.parametrize("output_type", ["mkv", "webm", "mp3"])
def test_non_mp4_family_output_keeps_default_timescale(
    monkeypatch, safe_path_test_settings, output_type
):
    """The timescale option is only valid for the MP4/MOV muxers."""
    ffmpeg_cmd = _convert_and_capture(
        monkeypatch, safe_path_test_settings, "mov", output_type
    )

    assert '-video_track_timescale' not in ffmpeg_cmd

def assert_infinite_loop(cmd):
    """Assert that the command loops infinitely via -plays 0."""
    assert '-plays' in cmd
    assert cmd[cmd.index('-plays') + 1] == '0'


def test_gif_to_apng_loops_without_scale_filter(monkeypatch, safe_path_test_settings):
    """GIF -> APNG must loop infinitely and must NOT apply the fps/scale cap.

    The fps/scale cap is only for real video sources (e.g. mp4 -> apng).
    Animated-to-animated conversions should preserve the original dimensions.
    """
    input_file = safe_path_test_settings.upload_dir / f"{'a' * 31}1.gif"
    input_file.write_bytes(b"GIF89a fixture")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="gif",
        output_type="apng",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert_infinite_loop(ffmpeg_cmd)
    assert _vf_value(ffmpeg_cmd) is None
    assert '-pix_fmt' not in ffmpeg_cmd


def test_apng_to_gif_loops_without_scale_filter(monkeypatch, safe_path_test_settings):
    """APNG -> GIF must loop infinitely without the fps/scale cap."""
    input_file = safe_path_test_settings.upload_dir / f"{'b' * 31}1.apng"
    input_file.write_bytes(b"\x89PNG\r\n\x1a\n fixture")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="apng",
        output_type="gif",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert_infinite_loop(ffmpeg_cmd)
    assert _vf_value(ffmpeg_cmd) is None
    assert '-pix_fmt' not in ffmpeg_cmd


def test_gif_to_webp_loops_without_scale_filter(monkeypatch, safe_path_test_settings):
    """GIF -> WebP must loop and not apply the fps/scale cap."""
    input_file = safe_path_test_settings.upload_dir / f"{'c' * 31}1.gif"
    input_file.write_bytes(b"GIF89a fixture")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="gif",
        output_type="webp",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert_infinite_loop(ffmpeg_cmd)
    assert _vf_value(ffmpeg_cmd) is None
    assert '-pix_fmt' not in ffmpeg_cmd


def test_webp_to_gif_loops_without_scale_filter(monkeypatch, safe_path_test_settings):
    """WebP -> GIF must loop and not apply the fps/scale cap."""
    input_file = safe_path_test_settings.upload_dir / f"{'a' * 31}2.webp"
    input_file.write_bytes(b"RIFF fixture")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="webp",
        output_type="gif",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert_infinite_loop(ffmpeg_cmd)
    assert _vf_value(ffmpeg_cmd) is None
    assert '-pix_fmt' not in ffmpeg_cmd


def test_webp_to_apng_loops_without_scale_filter(monkeypatch, safe_path_test_settings):
    """WebP -> APNG must loop and not apply the fps/scale cap."""
    input_file = safe_path_test_settings.upload_dir / f"{'b' * 31}2.webp"
    input_file.write_bytes(b"RIFF fixture")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="webp",
        output_type="apng",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert_infinite_loop(ffmpeg_cmd)
    assert _vf_value(ffmpeg_cmd) is None
    assert '-pix_fmt' not in ffmpeg_cmd


def test_apng_to_webp_loops_without_scale_filter(monkeypatch, safe_path_test_settings):
    """APNG -> WebP must loop and not apply the fps/scale cap."""
    input_file = safe_path_test_settings.upload_dir / f"{'c' * 31}2.apng"
    input_file.write_bytes(b"\x89PNG\r\n\x1a\n fixture")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="apng",
        output_type="webp",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert_infinite_loop(ffmpeg_cmd)
    assert _vf_value(ffmpeg_cmd) is None
    assert '-pix_fmt' not in ffmpeg_cmd


def test_mp4_to_webp_applies_scale_filter(monkeypatch, safe_path_test_settings):
    """MP4 -> WebP (video to animated image) must apply the fps/scale cap."""
    input_file = safe_path_test_settings.upload_dir / f"{'1' * 31}3.mp4"
    input_file.write_bytes(b"\x00\x00\x00\x18ftypmp42")

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="mp4",
        output_type="webp",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    assert_infinite_loop(ffmpeg_cmd)
    assert _vf_value(ffmpeg_cmd) == 'fps=10,scale=320:-1:flags=lanczos'
    assert '-pix_fmt' not in ffmpeg_cmd


def test_animated_webp_to_mp4_stages_input_as_apng(monkeypatch, safe_path_test_settings):
    """Animated WebP input should be staged as APNG before FFmpeg reads it."""
    input_file = safe_path_test_settings.upload_dir / f"{'2' * 31}4.webp"
    frames = [
        Image.new('RGBA', (16, 16), color)
        for color in ((255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255))
    ]
    frames[0].save(
        input_file,
        format='WEBP',
        save_all=True,
        append_images=frames[1:],
        duration=80,
        loop=0,
    )

    calls: list[list[str]] = []
    monkeypatch.setattr(
        "converters.ffmpeg_convert.subprocess.run", _fake_run_capturing(calls)
    )

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="webp",
        output_type="mp4",
    )
    converter.convert()

    ffmpeg_cmd = calls[-1]
    ffmpeg_input = ffmpeg_cmd[ffmpeg_cmd.index('-i') + 1]
    assert ffmpeg_input.endswith('.apng')
    assert ffmpeg_input != str(input_file)
    assert _vf_value(ffmpeg_cmd) == 'pad=ceil(iw/2)*2:ceil(ih/2)*2'
    assert '-pix_fmt' in ffmpeg_cmd


def test_webp_cannot_convert_to_audio(safe_path_test_settings):
    """WebP is an animated image format — converting to audio must be rejected."""
    input_file = safe_path_test_settings.upload_dir / f"{'b' * 31}3.webp"
    input_file.write_bytes(b"RIFF fixture")

    converter = FFmpegConverter(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        input_type="webp",
        output_type="mp3",
    )
    assert converter.can_convert() is False

def _video_stream(**overrides):
    return dict(dict(codec_type='video', codec_name='h264', pix_fmt='yuv420p',
                     width=320, height=240, field_order='progressive'), **overrides)


@pytest.mark.parametrize('codec', [
    'h264', 'hevc', 'vp8', 'vp9', 'mpeg1video', 'mpeg2video', 'mpeg4', 'mjpeg', 'vc1', 'wmv3', 'av1',
])
def test_nvdec_codec_selection(codec):
    probe = {'streams': [_video_stream(codec_name=codec), {'codec_type': 'audio'}]}
    assert FFmpegConverter._nvdec_decoder(probe) == codec


@pytest.mark.parametrize('streams', [
    [], [_video_stream(), _video_stream()], [_video_stream(codec_name='ffv1')],
    [_video_stream(width=319)], [_video_stream(height=None)],
    [_video_stream(pix_fmt='yuv420p10le')], [_video_stream(color_range='pc')],
    [_video_stream(field_order='tt')], [_video_stream(tags={'ALPHA_MODE': '1'})],
    [_video_stream(disposition={'attached_pic': 1})],
    [_video_stream(side_data_list=[{'side_data_type': 'Display Matrix'}])],
])
def test_nvdec_keeps_software_frame_processing(streams):
    assert FFmpegConverter._nvdec_decoder({'streams': streams}) is None


@pytest.mark.parametrize('reject_hardware', [False, True])
@pytest.mark.parametrize('overwrite', [False, True])
def test_nvdec_attempt_and_retry(monkeypatch, safe_path_test_settings, ffmpeg_env, reject_hardware, overwrite):
    monkeypatch.setenv("TRANSMUTE_FFMPEG_ACCEL", "nvidia")
    src = safe_path_test_settings.upload_dir / f"{'a'*32}.mkv"
    src.touch()
    converter = FFmpegConverter(str(src), str(safe_path_test_settings.output_dir), 'mkv', 'mp4')
    monkeypatch.setattr(converter, 'get_media_probe_data', lambda: {'streams': [_video_stream()]})
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if '-hwaccel' in cmd:
            assert cmd.index('h264') < cmd.index('-i') < cmd.index('h264_nvenc')
            assert '-vf' not in cmd and cmd[cmd.index('-pix_fmt') + 1] == 'cuda'
            if reject_hardware:
                Path(cmd[-1]).write_bytes(b'partial')
                raise subprocess.CalledProcessError(1, cmd, stderr='decoder unavailable')
        else:
            assert 'h264_nvenc' in cmd and 'yuv420p' in cmd
            assert _vf_value(cmd) == 'pad=ceil(iw/2)*2:ceil(ih/2)*2'
        Path(cmd[-1]).write_bytes(b'complete')

    monkeypatch.setattr('converters.ffmpeg_convert.subprocess.run', run)
    out, = converter.convert(overwrite=overwrite)
    assert '-hwaccel' in calls[0]
    assert len(calls) == (2 if reject_hardware else 1)
    assert Path(out).read_bytes() == b'complete'
    assert list(safe_path_test_settings.output_dir.iterdir()) == [Path(out)]


@pytest.mark.parametrize(('accel', 'fmt'), [(None, 'mp4'), ('none', 'mp4'), ('nvidia', 'webm'), ('nvidia', 'mp3')])
def test_hardware_decoding_requires_nvenc_output(monkeypatch, safe_path_test_settings, ffmpeg_env, accel, fmt):
    if accel:
        monkeypatch.setenv("TRANSMUTE_FFMPEG_ACCEL", accel)
    monkeypatch.setattr(FFmpegConverter, 'get_media_probe_data', lambda self: {'streams': [_video_stream()]})
    cmd = _convert_and_capture(monkeypatch, safe_path_test_settings, 'mkv', fmt)
    assert '-hwaccel' not in cmd
    assert 'h264_nvenc' not in cmd


def _fake_ffprobe_stdout(payload: str):
    def fake_run(cmd, *args, **kwargs):
        class Result:
            stdout = payload
            stderr = ""

        return Result()

    return fake_run


def test_video_only_3gp_excludes_audio_formats(monkeypatch, tmp_path):
    """A 3gp container with only a video stream must not offer audio output targets."""
    import json

    video_file = tmp_path / "video_only.3gp"
    video_file.write_bytes(b"3gp fixture")
    probe_json = json.dumps({"streams": [{"codec_type": "video", "codec_name": "h264"}]})
    monkeypatch.setattr("converters.ffmpeg_convert.subprocess.run", _fake_ffprobe_stdout(probe_json))

    compatible = FFmpegConverter.get_formats_compatible_with("3gp", file_path=video_file)

    assert "mp4" in compatible
    assert "mkv" in compatible
    assert "aac" not in compatible
    assert "mp3" not in compatible
    assert "wav" not in compatible


def test_audio_only_container_excludes_video_formats(monkeypatch, tmp_path):
    """Containers with audio only (ignoring attached_pic cover art) exclude video targets."""
    import json

    audio_file = tmp_path / "audio_only.3gp"
    audio_file.write_bytes(b"3gp audio fixture")
    probe_json = json.dumps({
        "streams": [
            {"codec_type": "audio", "codec_name": "aac"},
            {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
        ]
    })
    monkeypatch.setattr("converters.ffmpeg_convert.subprocess.run", _fake_ffprobe_stdout(probe_json))

    compatible = FFmpegConverter.get_formats_compatible_with("3gp", file_path=audio_file)

    assert "mp3" in compatible
    assert "aac" in compatible
    assert "mp4" not in compatible
    assert "avi" not in compatible
    assert "gif" not in compatible


def test_container_with_video_and_audio_keeps_both(monkeypatch, tmp_path):
    import json

    media_file = tmp_path / "both.3gp"
    media_file.write_bytes(b"3gp both fixture")
    probe_json = json.dumps({
        "streams": [
            {"codec_type": "video", "codec_name": "h264"},
            {"codec_type": "audio", "codec_name": "aac"},
        ]
    })
    monkeypatch.setattr("converters.ffmpeg_convert.subprocess.run", _fake_ffprobe_stdout(probe_json))

    compatible = FFmpegConverter.get_formats_compatible_with("3gp", file_path=media_file)

    assert "mp4" in compatible
    assert "aac" in compatible
    assert "mp3" in compatible


def test_probe_failure_falls_back_to_format_level_compatibility(monkeypatch, tmp_path):
    media_file = tmp_path / "unreadable.3gp"
    media_file.write_bytes(b"corrupt")

    def failing_run(cmd, *args, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr="probe failed")

    monkeypatch.setattr("converters.ffmpeg_convert.subprocess.run", failing_run)

    compatible = FFmpegConverter.get_formats_compatible_with("3gp", file_path=media_file)

    assert "mp4" in compatible
    assert "aac" in compatible


@pytest.mark.skipif(
    not Path(FFmpegConverter.ffmpeg_path).exists() or not Path(FFmpegConverter.ffprobe_path).exists(),
    reason="ffmpeg and ffprobe binaries are required for real container probing test",
)
def test_real_ffprobe_filters_video_only_3gp(tmp_path):
    """End-to-end check with real ffmpeg/ffprobe on a generated video-only .3gp."""
    sample_3gp = tmp_path / "silent.3gp"
    subprocess.run(
        [
            FFmpegConverter.ffmpeg_path,
            "-y",
            "-f", "lavfi",
            "-i", "color=c=black:s=176x144:d=0.2:r=15",
            "-c:v", "h263",
            str(sample_3gp),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    compatible = FFmpegConverter.get_formats_compatible_with("3gp", file_path=sample_3gp)
    assert "mp4" in compatible
    assert "aac" not in compatible
    assert "mp3" not in compatible


def test_probe_uses_file_protocol_whitelist_and_caches_results(monkeypatch, tmp_path):
    """ffprobe must restrict protocols to local files and cache unchanged file availability."""
    import json

    video_file = tmp_path / "cached_video.3gp"
    video_file.write_bytes(b"3gp bytes")
    cmds: list[list[str]] = []

    def counting_run(cmd, *args, **kwargs):
        cmds.append(cmd)

        class Result:
            stdout = json.dumps({"streams": [{"codec_type": "video", "codec_name": "h264"}]})
            stderr = ""

        return Result()

    monkeypatch.setattr("converters.ffmpeg_convert.subprocess.run", counting_run)

    first = FFmpegConverter.get_formats_compatible_with("3gp", file_path=video_file)
    second = FFmpegConverter.get_formats_compatible_with("3gp", file_path=video_file)

    assert first == second
    assert "aac" not in first
    assert len(cmds) == 1
    assert "-protocol_whitelist" in cmds[0]
    assert cmds[0][cmds[0].index("-protocol_whitelist") + 1] == "file"
