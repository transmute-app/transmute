"""Shared helpers for driving LibreOffice in headless mode."""

import os
import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path

from core import validate_safe_path
from .converter_interface import ConverterInterface

# LibreOffice binary paths by platform
_SOFFICE_PATHS = {
    'darwin': '/Applications/LibreOffice.app/Contents/MacOS/soffice',
    'linux': '/usr/bin/soffice',
    'win32': 'C:\\Program Files\\LibreOffice\\program\\soffice.exe',
}

soffice_path = _SOFFICE_PATHS.get(sys.platform, 'soffice')


def soffice_available() -> bool:
    """Return True when the LibreOffice binary can be executed."""
    try:
        subprocess.run(  # nosec B603
            [soffice_path, '--headless', '--version'],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


def _component_available(component: str) -> bool:
    """Linux distributions can install LibreOffice components separately."""
    if not soffice_available():
        return False
    if sys.platform == 'linux':
        installation = Path(soffice_path).resolve().parent.parent
        return (installation / 'share' / 'registry' / f'{component}.xcd').is_file()
    return True


def calc_available() -> bool:
    return _component_available('calc')


def writer_available() -> bool:
    return _component_available('writer')


def run_soffice(
    input_file: str,
    output_dir: str,
    lo_format: str,
    timeout: int = 120,
    *,
    input_filter: str | None = None,
) -> str:
    """
    Convert ``input_file`` with ``soffice --convert-to`` and return the output path.

    Each call uses a throwaway user profile so concurrent conversions do not
    contend on LibreOffice's profile lock.
    """
    output_path = os.path.join(output_dir, f"{Path(input_file).stem}.{lo_format}")

    with tempfile.TemporaryDirectory() as user_install_dir:
        cmd = [
            soffice_path,
            '--headless',
            '--norestore',
            f'-env:UserInstallation=file://{user_install_dir}',
            *([f'--infilter={input_filter}'] if input_filter else []),
            '--convert-to', lo_format,
            '--outdir', output_dir,
            input_file,
        ]

        subprocess.run(  # nosec B603
            cmd,
            capture_output=True,
            text=True,
            check=True,
            timeout=timeout,
        )

    if not os.path.exists(output_path):
        raise RuntimeError(
            f"LibreOffice did not produce the expected file: {output_path}"
        )

    return output_path


class StagedOfficeConverter(ConverterInterface):
    """Publish a single Writer or Calc export only after it succeeds."""

    @classmethod
    def get_formats_compatible_with(cls, format_type: str) -> set[str]:
        if format_type.lower() not in cls.supported_input_formats:
            return set()
        return cls.supported_output_formats.copy()

    def can_convert(self) -> bool:
        return self.output_type in self.get_formats_compatible_with(self.input_type)

    def _export(self, tmp: str) -> str:
        raise NotImplementedError

    def convert(self, overwrite: bool = True, quality: str | None = None) -> list[str]:
        if not self.can_convert():
            raise ValueError(f"Conversion from {self.input_type} to {self.output_type} is not supported.")

        validate_safe_path(self.input_file)
        if not os.path.isfile(self.input_file):
            raise FileNotFoundError(f"Input file not found: {self.input_file}")

        target = Path(self.output_dir) / f"{Path(self.input_file).stem}.{self.output_type}"
        validate_safe_path(target)
        if not overwrite and target.is_file():
            return [str(target)]

        # soffice can exit successfully without creating a file. A fresh
        # directory prevents an older export from hiding that failure.
        with tempfile.TemporaryDirectory(dir=self.output_dir) as tmp:
            Path(self._export(tmp)).replace(target)
        return [str(target)]
