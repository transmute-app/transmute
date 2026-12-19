import subprocess  # nosec B404
import sys
import os
import math
import json
import logging
import time
import shutil
import tempfile
import threading

from collections import OrderedDict
from pathlib import Path
from typing import Optional
from .converter_interface import ConverterInterface
from core import get_settings, validate_safe_path

class FFmpegConverter(ConverterInterface):
    _m2ts_formats = {'mts', 'm2ts'}
    _mobile_formats = {'3gp', '3g2'}
    video_formats: set = {
        'mp4',
        'avi',
        'mov',
        'mkv',
        'webm',
        'flv',
        'wmv',
        'mpeg',
        'm4v',
        'gif',
        'apng',
        'ts',
        'ogv',
        'asf',
        'f4v',
        'fli',
        'flc',
        'webp'
    } | _mobile_formats | _m2ts_formats
    # Formats FFmpeg can decode but not encode
    _decode_only_formats: set = {
        'fli',
        'flc',
        # Sony OpenMG / ATRAC3 audio container (.oma, also .aa3).
        # FFmpeg ships ATRAC3 decoders but no encoder in standard builds, so
        # .oma files can be converted out to other audio formats but cannot
        # be produced. DRM-protected OpenMG files are not supported.
        'oma',
        'aa3',
    }
    audio_formats: set = {
        'mp3',
        'wav',
        'aac',
        'flac',
        # Ambiguous .ogg files have narrower routes in the Ogg audio converters.
        'wma',
        'm4a',
        'opus',
        'aiff',
        'mp2',
        'ac3',
        # 'amr' excluded: requires libopencore-amrnb which is not compiled
        # into standard FFmpeg builds (encoder amr_nb unavailable)
        'oga',
        'mka',
        'oma',
        'aa3',
        'm4b', #issue (#210)
    }
    _quality_crf_video_formats = {
        'mp4', 'avi', 'mov', 'mkv', 'webm', 'ts', 'ogv', 'f4v', 'm4v',
    } | _mobile_formats | _m2ts_formats
    _quality_qscale_video_formats = {'flv', 'mpeg', 'wmv', 'asf'}
    formats_with_qualities = _quality_crf_video_formats | _quality_qscale_video_formats | {
        'mp3', 'aac', 'wma', 'm4a', 'opus', 'mp2', 'ac3', 'oga', 'm4b',
    }
    supported_input_formats: set = video_formats | audio_formats
    supported_output_formats: set = (video_formats | audio_formats) - _decode_only_formats
    _hw_h264_outputs = {'mp4', 'mov', 'm4v', 'mkv', 'avi', 'ts', 'f4v', 'flv'} | _mobile_formats | _m2ts_formats
    # FFmpeg's native codec decoders retain stream timing and color metadata
    # while NVDEC supplies CUDA frames directly to the encoder.
    _nvdec_codecs = {'av1', 'h264', 'hevc', 'mjpeg', 'mpeg1video', 'mpeg2video',
                     'mpeg4', 'vc1', 'wmv3', 'vp8', 'vp9'}
    # MP4/MOV store each video sample's duration as a 32-bit count of track
    # timescale ticks. FFmpeg derives that timescale from the source frame
    # rate, which for variable frame rate input (e.g. macOS screen recordings,
    # which emit no frames while the screen is static) can be a large, odd
    # value. A long gap between two frames then overflows and muxing fails
    # with "Not yet implemented in FFmpeg, patches welcome". A fixed 90 kHz
    # timescale keeps the VFR timing and fits gaps of up to ~6.6 hours.
    _mov_family_formats: set = {'mp4', 'mov', 'm4v'}
    video_track_timescale_args: list = ['-video_track_timescale', '90000']

    ffmpeg_paths = {
        'darwin': '/opt/homebrew/bin/ffmpeg',
        'linux': '/usr/bin/ffmpeg',
        'win32': 'C:\\Program Files\\ffmpeg\\bin\\ffmpeg.exe',
    }
    ffprobe_paths = {
        'darwin': '/opt/homebrew/bin/ffprobe',
        'linux': '/usr/bin/ffprobe',
        'win32': 'C:\\Program Files\\ffmpeg\\bin\\ffprobe.exe',
    }
    ffmpeg_path = ffmpeg_paths.get(sys.platform, 'ffmpeg')
    ffprobe_path = ffprobe_paths.get(sys.platform, 'ffprobe')
    min_timeout_seconds = 30
    timeout_seconds_per_mb = 20
    max_timeout_seconds = 86400 # 24h

    def __init__(self, input_file: str, output_dir: str, input_type: str, output_type: str):
        """
        Initialize FFmpeg converter.
        
        Args:
            input_file: Path to the input audio/video file
            output_dir: Directory where the converted file will be saved
            input_type: Input file format (e.g., 'mp4', 'avi', 'mp3', 'wav')
            output_type: Output file format (e.g., 'mp4', 'avi', 'mp3', 'wav')
        """
        super().__init__(input_file, output_dir, input_type, output_type)
    
    @classmethod
    def can_register(cls) -> bool:
        """
        Check if FFmpeg is available for registration.
        
        Returns:
            True if FFmpeg is available, False otherwise.
        """
        try:
            # Subprocess is safe here because the command is constructed without
            # user input.
            subprocess.run([cls.ffmpeg_path, '-version'], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)  # nosec B603
            return True
        except (subprocess.CalledProcessError, FileNotFoundError):
            return False

    def can_convert(self) -> bool:
        """
        Check if the input file can be converted to the output format.
        
        Returns:
            True if conversion is possible, False otherwise
        """
        # Check if formats are supported
        if self.input_type not in self.supported_input_formats or self.output_type not in self.supported_output_formats:
            return False
        
        # Determine input and output categories
        input_is_audio = self.input_type in self.audio_formats
        output_is_video = self.output_type in self.video_formats
        
        # Invalid: Cannot convert audio-only to video format
        # (would need video content, not just audio)
        if input_is_audio and output_is_video:
            return False
        
        # Animated image formats contain no audio stream.
        # Extracting audio from them is not possible.
        _animated_image_only_formats = {'apng', 'gif', 'fli', 'flc', 'webp'}
        if self.input_type in _animated_image_only_formats and self.output_type in self.audio_formats:
            return False

        # All other conversions are valid:
        # - Video to Video (convert)
        # - Video to Audio (extract audio)
        # - Audio to Audio (convert)
        return True

    def get_size_based_timeout_seconds(self) -> int:
        """Estimate a conversion timeout from input file size."""
        input_size_bytes = Path(self.input_file).stat().st_size
        input_size_mb = max(1, math.ceil(input_size_bytes / (1024 * 1024)))
        timeout_seconds = self.min_timeout_seconds + (input_size_mb * self.timeout_seconds_per_mb)
        return min(timeout_seconds, self.max_timeout_seconds)

    _stream_availability_cache: OrderedDict[tuple[str, int, int, int, int], tuple[bool, bool]] = OrderedDict()
    _stream_availability_cache_max = 512
    _stream_availability_lock = threading.Lock()

    @classmethod
    def _probe_file_media_data(cls, file_path: str | Path) -> dict | None:
        """Run ffprobe on ``file_path`` and return parsed JSON metadata, or ``None`` on failure."""
        try:
            result = subprocess.run(  # nosec B603
                [
                    cls.ffprobe_path,
                    '-v', 'error',
                    '-print_format', 'json',
                    '-show_format',
                    '-show_streams',
                    '-protocol_whitelist', 'file',
                    str(file_path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
                timeout=10,
            )
            return json.loads(result.stdout)
        except (
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            FileNotFoundError,
            OSError,
            json.JSONDecodeError,
        ):
            return None

    @classmethod
    def _probe_stream_availability(cls, file_path: str | Path) -> tuple[bool, bool] | None:
        """Return ``(has_video, has_audio)`` from ffprobe streams, or ``None`` if unavailable.

        Returns ``None`` when the file is missing, ffprobe fails, or no video/audio
        streams are reported so callers can safely fall back to extension-level rules.
        Results are cached in-memory by resolved path and file stat metadata so
        repeated listings do not re-spawn ffprobe for unchanged files.
        """
        path = Path(file_path)
        try:
            stat_result = path.stat()
        except OSError:
            return None
        if not path.is_file():
            return None

        resolved_str = str(path.resolve())
        probe_fn = getattr(cls._probe_file_media_data, '__func__', cls._probe_file_media_data)
        cache_key = (
            resolved_str,
            stat_result.st_mtime_ns,
            stat_result.st_size,
            id(probe_fn),
            id(subprocess.run),
        )
        with cls._stream_availability_lock:
            cached = cls._stream_availability_cache.get(cache_key)
            if cached is not None:
                cls._stream_availability_cache.move_to_end(cache_key)
                return cached

        probe_data = cls._probe_file_media_data(path)
        if not probe_data:
            return None

        streams = probe_data.get('streams')
        if not isinstance(streams, list) or not streams:
            return None

        # Ignore embedded cover-art streams (attached_pic) when deciding if video exists.
        has_video = any(
            stream.get('codec_type') == 'video'
            and not (stream.get('disposition') or {}).get('attached_pic')
            for stream in streams
        )
        has_audio = any(stream.get('codec_type') == 'audio' for stream in streams)
        if not has_video and not has_audio:
            return None

        availability = (has_video, has_audio)
        with cls._stream_availability_lock:
            cls._stream_availability_cache[cache_key] = availability
            cls._stream_availability_cache.move_to_end(cache_key)
            while len(cls._stream_availability_cache) > cls._stream_availability_cache_max:
                cls._stream_availability_cache.popitem(last=False)

        return availability

    def get_media_probe_data(self) -> dict | None:
        """Return ffprobe metadata for timeout estimation.

        Timeout estimation should not fail conversions just because ffprobe is
        unavailable or a particular file cannot be probed, so this method
        returns ``None`` on probe failure and lets the caller fall back to a
        size-based heuristic.
        """
        validate_safe_path(self.input_file)
        return self._probe_file_media_data(self.input_file)

    @staticmethod
    def get_probe_duration_seconds(probe_data: dict) -> float:
        """Extract media duration from ffprobe output."""
        format_info = probe_data.get('format', {})
        duration = format_info.get('duration')
        if duration is not None:
            try:
                return max(0.0, float(duration))
            except (TypeError, ValueError):
                pass

        stream_durations = []
        for stream in probe_data.get('streams', []):
            stream_duration = stream.get('duration')
            if stream_duration is None:
                continue
            try:
                stream_durations.append(float(stream_duration))
            except (TypeError, ValueError):
                continue
        return max(stream_durations, default=0.0)

    @staticmethod
    def get_video_resolution_factor(probe_data: dict) -> float:
        """Estimate the transcode cost multiplier from the largest video stream."""
        max_pixels = 0
        for stream in probe_data.get('streams', []):
            if stream.get('codec_type') != 'video':
                continue
            width = stream.get('width') or 0
            height = stream.get('height') or 0
            if isinstance(width, int) and isinstance(height, int):
                max_pixels = max(max_pixels, width * height)

        if max_pixels <= 0:
            return 1.0

        baseline_pixels = 1280 * 720
        pixel_ratio = max_pixels / baseline_pixels

        return min(max(1.0, pixel_ratio ** 0.85), 12.0)

    def get_media_based_timeout_seconds(self, quality: Optional[str] = None, probe_data: dict | None = None) -> int | None:
        """Estimate timeout from media duration and stream characteristics."""
        if probe_data is None:
            probe_data = self.get_media_probe_data() or {}

        duration_seconds = self.get_probe_duration_seconds(probe_data)
        if duration_seconds <= 0:
            return None

        has_video_stream = any(
            stream.get('codec_type') == 'video'
            for stream in probe_data.get('streams', [])
        )

        if not has_video_stream:
            seconds_per_second = 0.8
        elif self.output_type in self.audio_formats:
            seconds_per_second = 1.5
        else:
            seconds_per_second = 1.5 * self.get_video_resolution_factor(probe_data)
            if quality == 'high':
                seconds_per_second *= 2.7
            elif quality == 'low':
                seconds_per_second *= 1.7

        timeout_seconds = self.min_timeout_seconds + math.ceil(duration_seconds * seconds_per_second)
        return min(timeout_seconds, self.max_timeout_seconds)

    def get_conversion_timeout_seconds(self, quality: Optional[str] = None, probe_data: dict | None = None) -> int:
        """Estimate a conversion timeout from media metadata with size fallback."""
        size_based_timeout = self.get_size_based_timeout_seconds()
        media_based_timeout = self.get_media_based_timeout_seconds(quality, probe_data)
        if media_based_timeout is None:
            return size_based_timeout
        return max(size_based_timeout, media_based_timeout)

    @classmethod
    def _nvdec_decoder(cls, probe_data: dict) -> str | None:
        # Preserve FFmpeg's automatic stream selection, autorotation, color
        # conversion and padding by taking the GPU path only when unambiguous.
        videos = [s for s in probe_data.get('streams', []) if s.get('codec_type') == 'video']
        if len(videos) != 1:
            return None
        stream = videos[0]
        tags = {k.lower(): v for k, v in stream.get('tags', {}).items()}
        if (stream.get('pix_fmt') != 'yuv420p'
                or stream.get('color_range') == 'pc'
                or stream.get('field_order') not in (None, 'unknown', 'progressive')
                or stream.get('disposition', {}).get('attached_pic')
                or tags.get('alpha_mode') == '1'
                or tags.get('rotate')
                or any(d.get('side_data_type') == 'Display Matrix' for d in stream.get('side_data_list', []))):
            return None
        if not all(isinstance(n, int) and n > 0 and n % 2 == 0 for n in (stream.get('width'), stream.get('height'))):
            return None
        codec = stream.get('codec_name')
        return codec if codec in cls._nvdec_codecs else None

    def _stage_animated_webp_input(self) -> str | None:
        """Repackage animated WebP input as APNG for FFmpeg.

        Debian FFmpeg builds used in production can encode WebP but still fail
        to decode animated WebP RIFF chunks (ANIM/ANMF). Pillow can decode the
        frames, so stage them as APNG and let FFmpeg continue from there.
        """
        if self.input_type != 'webp':
            return None

        from PIL import Image, ImageSequence, UnidentifiedImageError

        try:
            with Image.open(self.input_file) as image:
                if not getattr(image, 'is_animated', False) or getattr(image, 'n_frames', 1) <= 1:
                    return None

                frames = []
                durations = []
                for frame in ImageSequence.Iterator(image):
                    frames.append(frame.convert('RGBA'))
                    durations.append(max(1, int(frame.info.get('duration', 100))))
        except UnidentifiedImageError:
            return None

        temp_dir = tempfile.mkdtemp(prefix='ffmpeg-webp-', dir=self.output_dir)
        staged_input = Path(temp_dir) / f"{Path(self.input_file).stem}.apng"
        frames[0].save(
            staged_input,
            format='PNG',
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=0,
        )
        return str(staged_input)
    
    @classmethod
    def get_formats_compatible_with(
        cls,
        format_type: str,
        file_path: str | Path | None = None,
    ) -> set:
        """
        Get the set of compatible formats for conversion.

        Args:
            format_type: The input format to check compatibility for.
            file_path: Optional path to the concrete media file; when provided,
                containers are probed with ffprobe so targets requiring missing
                streams (e.g. audio targets for video-only containers) are excluded.

        Returns:
            Set of compatible formats.
        """
        from core import media_type_aliases
        fmt = media_type_aliases.get(format_type.lower(), format_type.lower())
        if fmt in cls.audio_formats:
            # For audio formats, compatible formats are other audio formats
            return (cls.audio_formats - cls._decode_only_formats) - {fmt}
        _animated_image_only_formats = {'apng', 'gif', 'fli', 'flc', 'webp'}
        if fmt in _animated_image_only_formats:
            # Animated images have no audio stream — only video targets
            return (cls.video_formats - cls._decode_only_formats - {fmt})

        if file_path is not None:
            availability = cls._probe_stream_availability(file_path)
            if availability is not None:
                has_video, has_audio = availability
                if has_video and not has_audio:
                    return (cls.video_formats - cls._decode_only_formats) - {fmt}
                if has_audio and not has_video:
                    return (cls.audio_formats - cls._decode_only_formats) - {fmt}

        return cls.supported_output_formats - {fmt}
    
    def convert(self, overwrite: bool = True, quality: Optional[str] = None) -> str:
        """
        Convert the input file to the output format using FFmpeg.
        
        Args:
            overwrite: Whether to overwrite existing output file (default: True)
            quality: Optional quality setting for video ('high', 'medium', 'low')
        
        Returns:
            Path to the converted output file
            
        Raises:
            FileNotFoundError: If input file doesn't exist
            ValueError: If the conversion is not supported
            RuntimeError: If FFmpeg conversion fails
        """
        if not os.path.isfile(self.input_file):
            raise FileNotFoundError(f"Input file not found: {self.input_file}")
        # File-aware compatibility checks may invoke ffprobe.
        validate_safe_path(self.input_file)
        if not self.can_convert():
            raise ValueError(f"Cannot convert {self.input_type} to {self.output_type}.")
        
        # Generate output filename
        input_filename = Path(self.input_file).stem
        output_file = os.path.join(self.output_dir, f"{input_filename}.{self.output_type}")
        
        probe_data = self.get_media_probe_data() or {}
        timeout_seconds = self.get_conversion_timeout_seconds(quality, probe_data)
        staged_input = self._stage_animated_webp_input()
        ffmpeg_input = staged_input or self.input_file
        input_args = [self.ffmpeg_path, '-y' if overwrite else '-n']
        output_args = []

        # When the output is an audio-only format, strip any video stream.
        # This prevents FFmpeg from attempting to encode video with a codec that
        # may not be available (e.g. theora for ogg, amr_nb for amr).
        if self.output_type in self.audio_formats:
            output_args.append('-vn')
        if self.output_type == 'ogg':
            # Vorbis VBR quality works for mono and low sample rates too.
            output_args.extend(['-c:a', 'libvorbis', '-q:a', {'low': '2', 'high': '8'}.get(quality, '5')])

        # Add quality settings for video formats using CRF/preset (libx264-based)
        accel_mode = get_settings().ffmpeg_accel
        use_nvenc = self.output_type in self._hw_h264_outputs and accel_mode == 'nvidia'
        use_qsv = self.output_type in self._hw_h264_outputs and accel_mode == 'qsv'
        use_vaapi = self.output_type in self._hw_h264_outputs and accel_mode == 'vaapi'
        if use_nvenc:
            # NVENC uses a target quality in VBR mode. Leave bitrate uncapped.
            cq = {'high': '18', 'low': '28'}.get(quality, '23')
            output_args.extend(['-c:v', 'h264_nvenc', '-rc', 'vbr', '-cq', cq, '-b:v', '0'])
        elif use_qsv:
            q = {'high': '18', 'low': '28'}.get(quality, '23')
            output_args.extend(['-c:v', 'h264_qsv', '-global_quality', q])
        elif use_vaapi:
            # Constant QP on the same 18/23/28 scale as QSV/NVENC.
            q ={'high': '18', 'low': '28'}.get(quality, '23')
            output_args.extend(['-c:v', 'h264_vaapi', '-qp', q])
            # VAAPI encoders only accept hardware surfaces, so open the
            # device here and upload software frames with hwupload below.
            input_args.extend(['-vaapi_device', get_settings().ffmpeg_vaapi_device])
        elif quality and self.output_type in self._quality_crf_video_formats:
            if quality == 'high':
                output_args.extend(['-crf', '18', '-preset', 'slow'])
            elif quality == 'medium':
                output_args.extend(['-crf', '23', '-preset', 'medium'])
            elif quality == 'low':
                output_args.extend(['-crf', '28', '-preset', 'fast'])

        # Quality settings for video formats whose default codecs use qscale
        elif quality and self.output_type in self._quality_qscale_video_formats:
            if quality == 'high':
                output_args.extend(['-q:v', '2'])
            elif quality == 'medium':
                output_args.extend(['-q:v', '5'])
            elif quality == 'low':
                output_args.extend(['-q:v', '9'])

        # Quality settings for lossy audio formats via bitrate
        _quality_audio_formats = {'mp3', 'aac', 'wma', 'm4a', 'opus', 'mp2', 'ac3', 'oga', 'm4b'}
        if quality and self.output_type in _quality_audio_formats:
            if self.output_type == 'ac3':
                bitrates = {'high': '448k', 'medium': '256k', 'low': '128k'}
            else:
                bitrates = {'high': '320k', 'medium': '192k', 'low': '96k'}
            bitrate = bitrates.get(quality)
            if bitrate:
                output_args.extend(['-b:a', bitrate])

        # Video filters must be passed as a single -vf argument: FFmpeg only
        # honours one simple filtergraph per output, so emitting -vf more than
        # once would silently discard all but the last.  Collect filters here
        # and append the combined chain below.
        frame_args = []
        video_filters: list[str] = []

        # Animated image formats encode every frame as a full image.  Without
        # constraints a long or high-resolution video produces enormous output
        # and takes extremely long.  Cap the frame rate and resolution so the
        # conversion stays practical.
        _animated_image_formats = {'apng', 'gif', 'fli', 'flc', 'webp'}
        if self.output_type in _animated_image_formats:
            if self.input_type not in _animated_image_formats:
                #only cap fps/scale when converting from a real video source
                video_filters.append('fps=10,scale=320:-1:flags=lanczos')
            output_args.extend(['-plays', '0'])  # loop infinitely for GIF/APNG

        # GIF frame delays can yield rates such as 10 or 12.5 fps, which
        # MPEG-1 rejects. Keep the existing FLI/FLC fallback for all outputs.
        if self.input_type in {'fli', 'flc'} or (self.input_type == 'gif' and self.output_type == 'mpeg'):
            output_args.extend(['-r', '25'])

        if self.output_type == 'mpeg':
            # MPEG-1 has 12-bit dimensions. Leave room for even padding below
            # and preserve the aspect ratio without upscaling smaller inputs.
            video_filters.append("scale='min(4094,iw)':'min(4094,ih)':force_original_aspect_ratio=decrease")
            # Oversized frames can still overflow the muxer's default buffer
            # after scaling. Avoid imposing a bitrate limit on ordinary inputs.
            if any(
                isinstance(dimension, int) and dimension > 4094
                for stream in probe_data.get('streams', [])
                for dimension in (stream.get('width'), stream.get('height'))
            ):
                output_args.extend(['-bufsize:v', '10M', '-maxrate:v', '50M'])

        # Most video codecs/containers cannot handle RGBA input (e.g. from
        # APNG).  Force yuv420p so the alpha channel is stripped before encoding.
        # Animated image outputs that natively support transparency are excluded.
        _alpha_safe_formats = {'apng', 'gif', 'webp'}
        if self.output_type in (self.video_formats - _alpha_safe_formats):
            if use_qsv:
                # h264_qsv takes nv12 (8-bit 4:2:0, same as yuv420p with
                # interleaved chroma); yuv420p is rejected with a warning and
                # silently swapped, so ask for nv12 directly.
                frame_args.extend(['-pix_fmt', 'nv12'])
            elif not use_vaapi:
                # VAAPI receives nv12 hardware surfaces from hwupload below;
                # forcing software yuv420p frames would defeat the upload.
                frame_args.extend(['-pix_fmt', 'yuv420p'])
            # yuv420p uses 4:2:0 chroma subsampling, which requires both
            # dimensions to be even; encoders like libx264 abort with
            # "height not divisible by 2" otherwise.  Odd-dimension sources are
            # common (especially GIFs), so pad up to the next even size.  Padding
            # rather than scaling keeps every source pixel and adds at most a
            # one-pixel border.
            video_filters.append('pad=ceil(iw/2)*2:ceil(ih/2)*2')

        if use_vaapi:
            # Convert to nv12 and upload to VAAPI surfaces after the software
            # filters (pad/scale); the encoder rejects software frames.
            video_filters.append('format=nv12,hwupload')

        if video_filters:
            frame_args.extend(['-vf', ','.join(video_filters)])

        # 3GP/3G2 default to H.263 video (limited to specific small resolutions)
        # and amr_nb audio (requires libopencore-amrnb, not in standard FFmpeg builds).
        # Force H.264 + AAC instead, which modern 3GP (3GPP Release 5+) fully supports.
        if (not use_nvenc and not use_qsv and not use_vaapi) and self.output_type in self._mobile_formats | self._m2ts_formats:
            output_args.extend(['-c:v', 'libx264'])
        if self.output_type in self._mobile_formats:
            output_args.extend(['-c:a', 'aac'])
        elif self.output_type in self._m2ts_formats:
            # Both extensions use 192-byte packets. FFmpeg only enables this
            # mode automatically for .m2ts. Use AC-3 for a recognized audio stream.
            output_args.extend(['-mpegts_m2ts_mode', '1', '-c:a', 'ac3'])

        if self.output_type in self._mov_family_formats:
            output_args.extend(self.video_track_timescale_args)

        decoder = None
        if use_nvenc and staged_input is None:
            decoder = self._nvdec_decoder(probe_data)

        def run(cmd, timeout):
            subprocess.run(  # nosec B603
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                check=True, timeout=timeout,
            )

        try:
            deadline = time.monotonic() + timeout_seconds
            if decoder and not (os.path.exists(output_file) and
                                (not overwrite or os.path.samefile(self.input_file, output_file))):
                # Keep an unsuccessful GPU attempt separate from the destination
                # so retrying with -n also works after FFmpeg wrote a partial file.
                with tempfile.TemporaryDirectory(dir=self.output_dir) as attempt_dir:
                    candidate = os.path.join(attempt_dir, os.path.basename(output_file))
                    try:
                        run([*input_args, '-xerror', '-abort_on', 'empty_output_stream',
                             '-hwaccel', 'cuda', '-hwaccel_output_format', 'cuda',
                             '-c:v', decoder, '-i', ffmpeg_input, *output_args, '-pix_fmt', 'cuda',
                             candidate], timeout_seconds)
                    except subprocess.CalledProcessError as exc:
                        logging.getLogger(__name__).info(
                            "Retrying %s with software decoding after FFmpeg exited with %s", decoder, exc.returncode
                        )
                    else:
                        if overwrite:
                            os.replace(candidate, output_file)
                        else:
                            os.link(candidate, output_file)
                        return [output_file]

            run([*input_args, '-i', ffmpeg_input, *output_args, *frame_args, output_file],
                max(0, deadline - time.monotonic()))
            return [output_file]
            
        except subprocess.CalledProcessError as e:
            error_msg = f"FFmpeg conversion failed: {e.stderr}"
            raise RuntimeError(error_msg)
        except subprocess.TimeoutExpired:
            raise RuntimeError(
                f"FFmpeg conversion timed out after {timeout_seconds} seconds. "
                "Try a smaller file or a faster conversion target."
            )
        except FileNotFoundError:
            raise RuntimeError(
                "FFmpeg not found. Please install FFmpeg: "
                "https://ffmpeg.org/download.html"
            )
        finally:
            if staged_input is not None:
                shutil.rmtree(Path(staged_input).parent, ignore_errors=True)


class OggAudioInputConverter(FFmpegConverter):
    """Only offer audio exports for a confirmed audio-only Ogg container."""

    supported_input_formats = {'ogg'}
    supported_output_formats = {'mp3', 'wav', 'flac', 'm4a', 'opus'}
    formats_with_qualities = {'mp3', 'm4a', 'opus'}

    @classmethod
    def can_register(cls) -> bool:
        return bool(shutil.which(cls.ffprobe_path)) and super().can_register()

    @classmethod
    def _probe_file_media_data(cls, file_path: str | Path) -> dict | None:
        data = super()._probe_file_media_data(file_path)
        if data and data.get('format', {}).get('format_name') == 'ogg':
            return data
        return None

    @classmethod
    def get_formats_compatible_with(cls, format_type: str, file_path: str | Path | None = None) -> set[str]:
        if format_type.lower() != 'ogg':
            return set()
        if file_path is not None and cls._probe_stream_availability(file_path) != (False, True):
            return set()
        return cls.supported_output_formats.copy()

    def can_convert(self) -> bool:
        # The catalog exporter checks pairs using placeholder paths.
        path = self.input_file if os.path.isfile(self.input_file) else None
        return self.output_type in self.get_formats_compatible_with(self.input_type, path)


class OggAudioOutputConverter(FFmpegConverter):
    """Keep Vorbis encoding independent of other FFmpeg audio routes."""

    supported_input_formats = {'mp3', 'wav', 'flac'}
    supported_output_formats = {'ogg'}
    audio_formats = supported_input_formats | supported_output_formats
    formats_with_qualities = {'ogg'}

    @classmethod
    def can_register(cls) -> bool:
        try:
            result = subprocess.run(  # nosec B603
                [cls.ffmpeg_path, '-hide_banner', '-encoders'],
                capture_output=True, text=True, check=True, timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return 'libvorbis' in result.stdout.split()

    @classmethod
    def get_formats_compatible_with(cls, format_type: str) -> set[str]:
        return cls.supported_output_formats.copy() if format_type.lower() in cls.supported_input_formats else set()
