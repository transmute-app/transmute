import os
import shutil
import subprocess  # nosec B404
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import py7zr
import rarfile

from core import get_file_extension, media_type_aliases, media_type_extensions, validate_safe_path

from .converter_interface import ConverterInterface


class CalibreConverter(ConverterInterface):
    supported_input_formats = {
        'epub', 'kepub', 'mobi', 'pdf', 'pdf/a', 'pdf/x', 'pdf/e', 'pdf/ua',
        'pdf/vt', 'azw3', 'lrf', 'fb2', 'pdb',
    }
    supported_output_formats = {
        'epub', 'kepub', 'mobi', 'pdf', 'azw3', 'lrf', 'fb2', 'pdb', 'snb',
    }
    calibre_paths = {
        'darwin': '/Applications/calibre.app/Contents/MacOS/ebook-convert',
        'linux': '/usr/bin/ebook-convert',
        'win32': 'C:\\Program Files\\Calibre2\\ebook-convert.exe',
    }
    calibre_path = calibre_paths.get(sys.platform, 'ebook-convert')

    @classmethod
    def can_register(cls) -> bool:
        try:
            subprocess.run(  # nosec B603
                [cls.calibre_path, '--version'], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            return True
        except (OSError, subprocess.CalledProcessError):
            return False

    def can_convert(self) -> bool:
        return self.requested_output_type in self.get_formats_compatible_with(self.requested_input_type)

    @classmethod
    def get_formats_compatible_with(cls, format_type: str) -> set[str]:
        fmt = media_type_aliases.get(format_type.lower(), format_type.lower())
        if fmt not in cls.supported_input_formats:
            return set()
        if fmt.startswith('pdf'):
            return cls.supported_output_formats - {'pdf'}
        return cls.supported_output_formats - {fmt}

    @staticmethod
    def _get_input_stem(input_file: str) -> str:
        filename = Path(input_file).name
        extension = get_file_extension(filename)
        if extension:
            suffix = f'.{extension}'
            if filename.lower().endswith(suffix):
                return filename[:-len(suffix)]
        return Path(input_file).stem

    def _prepare_input(self, work: Path) -> tuple[Path, list[str]]:
        source = Path(self.input_file)
        if self.requested_input_type == 'kepub':
            # Calibre reads Kobo books through its EPUB reader.
            source = work / 'input.epub'
            shutil.copyfile(self.input_file, source)
        return source, []

    def _finish_output(self, output: Path) -> None:
        """Apply format-specific cleanup before publishing the staged file."""

    def convert(self, overwrite: bool = True, quality: str | None = None) -> list[str]:
        if not self.can_convert():
            raise ValueError(f"Conversion from {self.input_type} to {self.output_type} is not supported.")
        if not os.path.isfile(self.input_file):
            raise FileNotFoundError(f"Input file not found: {self.input_file}")

        stem = self._get_input_stem(self.input_file)
        extension = media_type_extensions.get(self.output_type, self.output_type)
        target = Path(self.output_dir) / f"{stem}.{extension}"
        validate_safe_path(self.input_file)
        validate_safe_path(target)
        if not overwrite and target.is_file():
            return [str(target)]

        # Calibre chooses the writer by the last suffix. Write .kepub first,
        # then publish as .kepub.epub so Kobo devices recognize the book.
        with TemporaryDirectory(dir=self.output_dir) as tmp:
            work = Path(tmp)
            output = work / f"output.{self.output_type}"
            try:
                source, options = self._prepare_input(work)
                subprocess.run(  # nosec B603
                    [self.calibre_path, str(source), str(output), *options],
                    capture_output=True, text=True, check=True, timeout=30,
                )
            except subprocess.CalledProcessError as exc:
                raise RuntimeError(f"Calibre conversion failed: {exc.stderr or exc.stdout or exc}") from exc
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Calibre conversion timed out after 30 seconds.") from exc
            if output.is_symlink() or not output.is_file() or not output.stat().st_size:
                raise RuntimeError("Calibre produced no output.")
            self._finish_output(output)
            output.replace(target)
        return [str(target)]


class CalibreComicConverter(CalibreConverter):
    """Keep comic exports separate from PDF conversion and archive renaming."""

    supported_input_formats = {'cbr', 'cbz', 'cb7'}
    supported_output_formats = {'epub', 'azw3', 'mobi', 'kepub'}

    @classmethod
    def _metadata_tool(cls) -> Path:
        # Docker symlinks ebook-convert into /usr/bin, leaving its siblings in /opt/calibre.
        binary = Path(cls.calibre_path).resolve()
        return binary.with_name('ebook-meta' + binary.suffix)

    @classmethod
    def can_register(cls) -> bool:
        return super().can_register() and os.access(cls._metadata_tool(), os.X_OK)

    def _has_multiple_pages(self) -> bool:
        reader = {'cbz': ZipFile, 'cbr': rarfile.RarFile, 'cb7': py7zr.SevenZipFile}[self.input_type]
        with reader(self.input_file) as archive:
            names = archive.namelist()
        return sum(
            Path(name).suffix.lower() in {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
            for name in names if not Path(name).name.startswith('.')
        ) > 1

    def _prepare_input(self, work: Path) -> tuple[Path, list[str]]:
        cover = work / 'cover'
        subprocess.run(  # nosec B603
            [str(self._metadata_tool()), self.input_file, '--get-cover', str(cover)],
            capture_output=True, text=True, check=True, timeout=30,
        )
        if not cover.is_file() or not cover.stat().st_size:
            raise RuntimeError("Comic archive contains no supported image pages.")

        # Keep color, original dimensions and double-page spreads intact.
        options = ['--no-process', '--output-profile=tablet', '--cover', str(cover)]
        # Kindle writers need body content in addition to the cover.
        if self.output_type in {'epub', 'kepub'} or self._has_multiple_pages():
            options.append('--remove-first-image')
        return Path(self.input_file), options


class CalibreDocumentConverter(CalibreConverter):
    """Leave document-to-EPUB and other publishing routes with Pandoc."""

    supported_input_formats = {'docx', 'odt', 'rtf', 'html', 'txt'}
    supported_output_formats = {'azw3', 'mobi', 'kepub'}

    def _prepare_input(self, work: Path) -> tuple[Path, list[str]]:
        # Give the reader a private resource root and a readable fallback title
        # for documents without metadata, instead of the upload's UUID.
        source = work / f'Document.{self.input_type}'
        shutil.copyfile(self.input_file, source)
        options = []
        if self.input_type == 'html':
            options.append('--max-levels=0')
        elif self.input_type == 'txt':
            options.append('--formatting-type=plain')
        return source, options


class KindleDocumentConverter(CalibreConverter):
    """Export unprotected Kindle books without widening other Calibre routes."""

    supported_input_formats = {'mobi', 'azw3'}
    supported_output_formats = {'docx', 'txt'}

    def _finish_output(self, output: Path) -> None:
        from ._kindle_document import tidy_docx, tidy_text

        if self.output_type == 'txt':
            tidy_text(output)
        else:
            tidy_docx(output)
