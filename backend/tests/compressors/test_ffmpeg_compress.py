"""Tests for FFmpegCompressor.

Command-construction tests do not need the FFmpeg binary. The VFR regression
test runs the real binary and is skipped when FFmpeg is not installed.
"""

import subprocess  # nosec B404
from pathlib import Path
from types import SimpleNamespace

import pytest

from compressors.ffmpeg_compress import FFmpegCompressor


requires_ffmpeg = pytest.mark.skipif(
    not FFmpegCompressor.can_register(),
    reason="The ffmpeg binary is not installed.",
)


def _make_compressor(tmp_path, media_type):
    return FFmpegCompressor(
        input_file=str(tmp_path / f"in.{media_type}"),
        output_dir=str(tmp_path),
        media_type=media_type,
    )


def _make_vfr_gap_mov(path: Path) -> None:
    """Write a small VFR .mov shaped like a macOS screen recording.

    Two 10 s bursts of frames separated by a ~120 s gap with no frames. The
    jittered timestamps and the prime source timescale give an odd
    avg_frame_rate (600001800/140132087) with r_frame_rate=240/1, so FFmpeg
    guesses a huge output track timescale and the gap overflows the 32-bit
    sample duration in the MP4/MOV muxer unless the timescale is pinned.
    """
    subprocess.run(  # nosec B603
        [
            FFmpegCompressor.ffmpeg_path,
            '-v', 'error', '-y',
            '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=30,trim=end_frame=600',
            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=145',
            '-filter_complex',
            "[0:v]settb=1/2400,"
            "setpts='((N*8 + mod(N*N,7))/240 + gte(N,300)*120.123457)/TB'[v]",
            '-map', '[v]', '-map', '1:a',
            '-fps_mode', 'passthrough',
            '-enc_time_base:v', '1/2400',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-bf', '0',
            '-c:a', 'aac',
            '-video_track_timescale', '1000003',
            '-t', '145',
            str(path),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


@pytest.mark.parametrize("media_type", ["mp4", "mov", "m4v"])
def test_mp4_family_output_uses_fixed_video_track_timescale(tmp_path, media_type):
    args = _make_compressor(tmp_path, media_type)._build_codec_args('balanced')

    assert '-video_track_timescale' in args
    assert args[args.index('-video_track_timescale') + 1] == '90000'


@pytest.mark.parametrize("media_type", ["mkv", "avi", "webm", "flv"])
def test_non_mp4_family_output_keeps_default_timescale(tmp_path, media_type):
    args = _make_compressor(tmp_path, media_type)._build_codec_args('balanced')

    assert '-video_track_timescale' not in args


@pytest.mark.parametrize(("accel", "encoder", "quality_flag"), [
    ("qsv", "h264_qsv", "-global_quality"),
    ("vaapi", "h264_vaapi", "-qp"),
])
def test_hardware_encoder_args(tmp_path, monkeypatch, accel, encoder, quality_flag):
    settings = SimpleNamespace(ffmpeg_accel=accel, tmp_dir=tmp_path)
    monkeypatch.setattr('compressors.ffmpeg_compress.get_settings', lambda: settings)

    args = _make_compressor(tmp_path, "mp4")._build_codec_args('balanced')

    assert args[args.index('-c:v') + 1] == encoder
    assert args[args.index(quality_flag) + 1] == '30'
    assert '-crf' not in args
    assert '-preset' not in args
    if accel == 'vaapi':
        # VAAPI only accepts hardware surfaces: pad to even dimensions in
        # software, then upload nv12 frames; no software -pix_fmt.
        assert '-pix_fmt' not in args
        assert args[args.index('-vf') + 1] == 'pad=ceil(iw/2)*2:ceil(ih/2)*2,format=nv12,hwupload'
    else:
        # Keep 8-bit 4:2:0 normalization so FFmpeg cannot negotiate 10-bit
        # p010le; nv12 is the 8-bit format h264_qsv accepts.
        assert args[args.index('-pix_fmt') + 1] == 'nv12'
        assert args[args.index('-vf') + 1] == 'pad=ceil(iw/2)*2:ceil(ih/2)*2'


def test_nvidia_accel_keeps_software_compression(tmp_path, monkeypatch):
    # NVIDIA compression is out of scope for #382 and handled in a separate
    # PR; enabling nvidia accel must not change the compressor's encoder.
    settings = SimpleNamespace(ffmpeg_accel='nvidia', tmp_dir=tmp_path)
    monkeypatch.setattr('compressors.ffmpeg_compress.get_settings', lambda: settings)

    args = _make_compressor(tmp_path, "mp4")._build_codec_args('balanced')

    assert args[args.index('-c:v') + 1] == 'libx264'
    assert 'h264_nvenc' not in args
    assert '-crf' in args


@pytest.mark.parametrize(("configured", "expected"), [
    (None, "/dev/dri/renderD128"),
    ("/dev/dri/renderD129", "/dev/dri/renderD129"),
])
def test_vaapi_compress_initializes_device_before_input(tmp_path, monkeypatch, configured, expected):
    settings = SimpleNamespace(ffmpeg_accel='vaapi', tmp_dir=tmp_path)
    if configured:
        settings.ffmpeg_vaapi_device = configured
    monkeypatch.setattr('compressors.ffmpeg_compress.get_settings', lambda: settings)
    monkeypatch.setattr('compressors.ffmpeg_compress.validate_safe_path', lambda path: None)

    input_file = tmp_path / "in.mp4"
    input_file.write_bytes(b'\x00' * 16)
    calls = []

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)

        class Result:
            stdout = ""
            stderr = ""

        return Result()

    monkeypatch.setattr('compressors.ffmpeg_compress.subprocess.run', fake_run)
    compressor = _make_compressor(tmp_path, "mp4")
    compressor.compress(compression_level='balanced')

    cmd = calls[-1]
    assert cmd.index('-vaapi_device') < cmd.index('-i')
    assert cmd[cmd.index('-vaapi_device') + 1] == expected
    assert cmd[cmd.index('-vf') + 1] == 'pad=ceil(iw/2)*2:ceil(ih/2)*2,format=nv12,hwupload'


@requires_ffmpeg
def test_compress_vfr_mov_with_long_frame_gap(monkeypatch, safe_path_test_settings):
    """Regression for #315: a VFR .mov with a long frame gap must compress."""
    monkeypatch.setattr(
        'compressors.ffmpeg_compress.get_settings', lambda: safe_path_test_settings
    )
    input_file = safe_path_test_settings.upload_dir / f"{'e' * 32}.mov"
    _make_vfr_gap_mov(input_file)

    compressor = FFmpegCompressor(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        media_type='mov',
    )
    output_files = compressor.compress(compression_level='max')

    output = Path(output_files[0])
    assert output.exists()
    # Smaller than the source means the re-encoded file was kept rather than
    # the original bytes being copied through.
    assert output.stat().st_size < input_file.stat().st_size


_EVEN_PAD_FILTER = 'pad=ceil(iw/2)*2:ceil(ih/2)*2'


@pytest.mark.parametrize("media_type", sorted(FFmpegCompressor._h264_video_formats))
def test_h264_output_pads_odd_dimensions_to_even(tmp_path, media_type):
    """libx264 with yuv420p needs even dimensions, so H.264 output is padded."""
    args = _make_compressor(tmp_path, media_type)._build_codec_args('balanced')

    assert '-vf' in args
    assert args[args.index('-vf') + 1] == _EVEN_PAD_FILTER


@pytest.mark.parametrize("media_type", ["webm", "flv", "mpeg", "wmv", "asf", "gif", "mp3"])
def test_non_h264_output_is_not_padded(tmp_path, media_type):
    args = _make_compressor(tmp_path, media_type)._build_codec_args('balanced')

    assert '-vf' not in args


@requires_ffmpeg
@pytest.mark.parametrize("media_type", ["mp4", "mkv"])
def test_compress_video_with_odd_dimensions(monkeypatch, safe_path_test_settings, media_type):
    """Regression for #394: a 321x241 video must compress, padded to 322x242."""
    monkeypatch.setattr(
        'compressors.ffmpeg_compress.get_settings', lambda: safe_path_test_settings
    )
    input_file = safe_path_test_settings.upload_dir / f"{'f' * 32}.{media_type}"
    subprocess.run(  # nosec B603
        [
            FFmpegCompressor.ffmpeg_path,
            '-v', 'error', '-y',
            '-f', 'lavfi', '-i', 'testsrc=size=321x241:rate=25:duration=2',
            # yuv444p has no chroma subsampling, so libx264 accepts odd sizes.
            '-c:v', 'libx264', '-pix_fmt', 'yuv444p', '-crf', '5',
            str(input_file),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    compressor = FFmpegCompressor(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        media_type=media_type,
    )
    output = Path(compressor.compress(compression_level='balanced')[0])

    probe = subprocess.run(  # nosec B603
        [
            FFmpegCompressor.ffprobe_path,
            '-v', 'error',
            '-select_streams', 'v:0',
            '-show_entries', 'stream=width,height',
            '-of', 'csv=p=0',
            str(output),
        ],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert probe.stdout.strip() == '322,242'


@pytest.mark.parametrize("media_type", sorted(FFmpegCompressor._multi_stream_video_formats))
def test_multi_stream_video_formats_map_all_video_and_audio_tracks(tmp_path, media_type):
    """Multi-track containers must explicitly map all video and audio streams."""
    args = _make_compressor(tmp_path, media_type)._build_codec_args('balanced')

    map_values = [args[i + 1] for i, token in enumerate(args) if token == '-map']
    if media_type == 'mkv':
        assert map_values == ['0:V?', '0:a?', '0:s?']
        assert args[args.index('-c:s') + 1] == 'copy'
    else:
        assert map_values == ['0:V?', '0:a?']
        assert '-c:s' not in args


@pytest.mark.parametrize(
    ("media_type", "subtitle_streams", "expected_sub_maps"),
    [
        (
            "mp4",
            [
                {"index": 2, "codec_type": "subtitle", "codec_name": "mov_text"},
                {"index": 3, "codec_type": "subtitle", "codec_name": "subrip"},
            ],
            ["0:2"],
        ),
        (
            "mp4",
            [{"index": 2, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle"}],
            [],
        ),
        (
            "webm",
            [
                {"index": 2, "codec_type": "subtitle", "codec_name": "webvtt"},
                {"index": 3, "codec_type": "subtitle", "codec_name": "ass"},
            ],
            ["0:2"],
        ),
        (
            "mkv",
            [
                {"index": 3, "codec_type": "subtitle", "codec_name": "subrip"},
                {"index": 4, "codec_type": "subtitle", "codec_name": "ass"},
                {"index": 5, "codec_type": "subtitle", "codec_name": "mov_text"},
            ],
            ["0:3", "0:4"],
        ),
        (
            "avi",
            [{"index": 2, "codec_type": "subtitle", "codec_name": "subrip"}],
            [],
        ),
    ],
)
def test_subtitle_stream_mapping_filters_by_container_compatibility(
    tmp_path, media_type, subtitle_streams, expected_sub_maps
):
    """Only muxer-compatible subtitle codecs are mapped with -c:s copy."""
    probe_data = {
        "streams": [
            {"index": 0, "codec_type": "video", "codec_name": "h264"},
            {"index": 1, "codec_type": "audio", "codec_name": "aac"},
            *subtitle_streams,
        ]
    }
    args = _make_compressor(tmp_path, media_type)._build_codec_args(
        'balanced', probe_data=probe_data
    )

    map_values = [args[i + 1] for i, token in enumerate(args) if token == '-map']
    assert map_values == ['0:V?', '0:a?', *expected_sub_maps]
    if expected_sub_maps:
        assert args[args.index('-c:s') + 1] == 'copy'
    else:
        assert '-c:s' not in args


@pytest.mark.parametrize("media_type", ["3gp", "f4v", "flv", "gif", "mp3"])
def test_non_multi_stream_formats_do_not_add_stream_mapping(tmp_path, media_type):
    args = _make_compressor(tmp_path, media_type)._build_codec_args('balanced')

    assert '-map' not in args
    assert '-c:s' not in args


@requires_ffmpeg
def test_compress_mkv_preserves_multiple_audio_tracks_and_language_metadata(
    monkeypatch, safe_path_test_settings
):
    """Regression for #400: compressing an MKV must keep all audio tracks and language tags."""
    monkeypatch.setattr(
        'compressors.ffmpeg_compress.get_settings', lambda: safe_path_test_settings
    )
    input_file = safe_path_test_settings.upload_dir / f"{'a' * 32}.mkv"
    subprocess.run(  # nosec B603
        [
            FFmpegCompressor.ffmpeg_path,
            '-v', 'error', '-y',
            '-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=25:duration=2',
            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=2',
            '-f', 'lavfi', '-i', 'sine=frequency=880:sample_rate=48000:duration=2',
            '-map', '0:v', '-map', '1:a', '-map', '2:a',
            '-c:v', 'libx264', '-crf', '5', '-preset', 'ultrafast',
            '-c:a', 'aac', '-b:a', '256k',
            '-metadata:s:a:0', 'language=eng',
            '-metadata:s:a:1', 'language=spa',
            str(input_file),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    compressor = FFmpegCompressor(
        input_file=str(input_file),
        output_dir=str(safe_path_test_settings.output_dir),
        media_type='mkv',
    )
    output = Path(compressor.compress(compression_level='balanced')[0])
    assert output.exists()
    assert output.stat().st_size < input_file.stat().st_size

    probe = subprocess.run(  # nosec B603
        [
            FFmpegCompressor.ffprobe_path,
            '-v', 'error',
            '-select_streams', 'a',
            '-show_entries', 'stream_tags=language',
            '-of', 'csv=p=0',
            str(output),
        ],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    languages = [line.strip() for line in probe.stdout.splitlines() if line.strip()]
    assert languages == ['eng', 'spa']
