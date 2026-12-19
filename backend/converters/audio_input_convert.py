"""Decode additional audio formats without expanding the general FFmpeg routes."""

from functools import lru_cache
from pathlib import Path
import shutil
import subprocess  # nosec B404

from core import validate_safe_path

from .ffmpeg_convert import FFmpegConverter


class AdditionalAudioInputConverter(FFmpegConverter):
    """Offer three audio exports after checking the container and its decoder."""

    supported_input_formats = {'amr', 'ape', 'au', 'caf', 'dsf', 'dts', 'eac3', 'tta', 'wv'}
    supported_output_formats = {'wav', 'flac', 'mp3'}
    audio_formats = supported_input_formats | supported_output_formats
    formats_with_qualities = {'mp3'}

    @staticmethod
    @lru_cache(maxsize=4)
    def _audio_decoders(ffmpeg_path: str) -> frozenset[str]:
        # -codecs uses ffprobe's codec names, even when the decoder name
        # differs (e.g. dca for DTS and amrnb for AMR-NB).
        try:
            result = subprocess.run(  # nosec B603
                [ffmpeg_path, '-hide_banner', '-codecs'],
                check=True, capture_output=True, text=True, timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return frozenset()
        # FFmpeg marks decodable audio as D.A or DEA (also encodable).
        return frozenset(
            line.split()[1] for line in result.stdout.splitlines()
            if line.lstrip().startswith(('D.A', 'DEA'))
        )

    @classmethod
    def can_register(cls) -> bool:
        return bool(shutil.which(cls.ffprobe_path) and cls._audio_decoders(cls.ffmpeg_path))

    @classmethod
    @lru_cache(maxsize=512)
    def _audio_info(cls, path: Path, mtime_ns: int, size: int) -> dict | None:
        # Cache just the fields needed for routing and encoding, never tags or artwork.
        data = cls._probe_file_media_data(path)
        if not data:
            return None
        streams = data.get('streams') or []
        if any(
            s.get('codec_type') == 'video' and not (s.get('disposition') or {}).get('attached_pic')
            for s in streams
        ):
            return None
        audio = next((s for s in streams if s.get('codec_type') == 'audio'), None)
        if not audio or audio.get('codec_name') not in cls._audio_decoders(cls.ffmpeg_path):
            return None
        try:
            rate = int(audio.get('sample_rate') or 0)
            channels = int(audio.get('channels') or 0)
            bits = int(audio.get('bits_per_raw_sample') or 0) or int(audio.get('bits_per_sample') or 0)
        except (TypeError, ValueError):
            return None
        if channels <= 0 or rate <= 0:
            return None
        return {
            'format': {
                'format_name': data.get('format', {}).get('format_name'),
                'duration': cls.get_probe_duration_seconds(data),
            },
            'streams': [{
                'codec_type': 'audio',
                'channels': channels,
                'sample_rate': rate,
                'sample_fmt': audio.get('sample_fmt'),
                'bits_per_raw_sample': bits,
            }],
        }

    @classmethod
    def _probe_audio(cls, file_path: str | Path, fmt: str) -> dict | None:
        path = Path(file_path)
        try:
            stat = path.stat()
        except OSError:
            return None
        info = cls._audio_info(path.resolve(), stat.st_mtime_ns, stat.st_size)
        return info if info and info['format']['format_name'] == fmt else None

    @classmethod
    def get_formats_compatible_with(cls, format_type: str, file_path: str | Path | None = None) -> set[str]:
        fmt = format_type.lower()
        if fmt not in cls.supported_input_formats:
            return set()
        if file_path is not None and not cls._probe_audio(file_path, fmt):
            return set()
        return cls.supported_output_formats.copy()

    def can_convert(self) -> bool:
        # The catalog exporter uses placeholder paths for format-only queries.
        source = Path(self.input_file)
        return self.output_type in self.get_formats_compatible_with(
            self.input_type, source if source.is_file() else None,
        )

    def get_media_probe_data(self) -> dict:
        validate_safe_path(self.input_file)
        info = self._probe_audio(self.input_file, self.input_type)
        if not info:
            raise ValueError('Cannot decode the supplied audio file.')
        return info

    def _audio_output_args(self, probe_data: dict, quality: str | None) -> list[str]:
        stream = probe_data['streams'][0]
        args = ['-vn', '-map', '0:a:0', '-xerror', '-abort_on', 'empty_output_stream']
        if self.output_type == 'mp3' and stream['channels'] > 2:
            args.extend(['-ac', '2'])
        elif self.output_type == 'wav':
            bits = stream['bits_per_raw_sample']
            if self.input_type in {'au', 'caf', 'wv'} and stream['sample_fmt'] in {'flt', 'fltp', 'dbl', 'dblp'}:
                args.extend(['-c:a', 'pcm_f32le'])
            elif bits > 24:
                args.extend(['-c:a', 'pcm_s32le'])
            elif bits > 16 or self.input_type == 'dsf':
                args.extend(['-c:a', 'pcm_s24le'])
        elif self.output_type == 'flac' and stream['sample_rate'] > 655_350:
            # Use the DSD64 PCM rate for high-rate sources such as DSD128.
            args.extend(['-ar', '352800'])
        return args
