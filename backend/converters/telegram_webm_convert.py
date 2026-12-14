"""A separate video sticker preset. Ordinary WebM uses FFmpegConverter."""

from pathlib import Path
import shutil
import subprocess  # nosec B404
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import uuid4

from .converter_interface import ConverterInterface
from .ffmpeg_convert import FFmpegConverter
from .sticker_media import FPS, STICKER_INPUTS, decode_ticks, supports_sticker_input, video_available


class TelegramWebMConverter(ConverterInterface):
    supported_input_formats = STICKER_INPUTS
    supported_output_formats = {"telegram-webm"}

    @classmethod
    def can_register(cls) -> bool:
        return video_available()

    @classmethod
    def get_formats_compatible_with(cls, format_type: str, file_path: str | Path | None = None) -> set:
        fmt = format_type.lower()
        if not supports_sticker_input(fmt, file_path) or (fmt == "svg" and not shutil.which("rsvg-convert")):
            return set()
        return cls.supported_output_formats.copy()

    def can_convert(self) -> bool:
        return self.output_type in self.get_formats_compatible_with(self.input_type)

    def convert(self, overwrite: bool = True, quality: str | None = None) -> list[str]:
        if not self.can_convert() or not self.can_register():
            raise ValueError("Telegram WebM requires FFmpeg and a supported image or video.")
        ticks = decode_ticks(Path(self.input_file), self.input_type, size=512, fps=30)
        with TemporaryDirectory(dir=self.output_dir) as tmp:
            target = Path(tmp) / "sticker.webm"
            for fps, crf in ((30, 30), (24, 40), (15, 50), (10, 58)):
                count = max(1, len(ticks) * fps // FPS)
                # The raw stream has no audio. Preserve duration at each retry.
                with TemporaryFile(dir=tmp) as frames:
                    for i in range(count):
                        frames.write(ticks[i * len(ticks) // count].tobytes())
                    frames.seek(0)
                    command = [
                        FFmpegConverter.ffmpeg_path, "-v", "error", "-y", "-f", "rawvideo",
                        "-pix_fmt", "rgba", "-s", "512x512", "-framerate", f"{count * FPS}/{max(2, len(ticks))}",
                        "-i", "-", "-an", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
                        "-auto-alt-ref", "0", "-b:v", "0", "-crf", str(crf), "-cpu-used", "4", str(target),
                    ]
                    try:
                        subprocess.run(  # nosec B603
                            command, stdin=frames, capture_output=True, timeout=45, check=True,
                        )
                    except (OSError, subprocess.SubprocessError) as exc:
                        raise ValueError("Could not encode Telegram WebM. FFmpeg needs VP9 support.") from exc
                if 0 < target.stat().st_size <= 256 * 1024:
                    return [str(target.rename(Path(self.output_dir) / f"{uuid4().hex}.webm"))]
        raise ValueError("This clip still exceeds the 256 KiB Telegram WebM limit. Try a simpler or shorter clip.")
