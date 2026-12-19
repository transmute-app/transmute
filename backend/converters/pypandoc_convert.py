import base64
import binascii
import csv
import os
import re
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from defusedxml import ElementTree as DefusedET
import pypandoc
from pathlib import Path
from typing import Optional, TextIO

from core.settings import get_settings
from .converter_interface import ConverterInterface
from .safe_resources import make_safe_url_fetcher


class PyPandocConverter(ConverterInterface):
    """
    Converter for document formats using pypandoc (a Python wrapper for Pandoc).
    Supports conversions between markdown, HTML, plain text, Word documents,
    reStructuredText, LaTeX, EPUB, and other document formats.
    """

    supported_input_formats: set = {
        'md',
        'html',
        'txt',
        'docx',
        'rst',
        'tex',
        'epub',
        'odt',
        'rtf',
        'org',
        'textile',
        'adoc',
        'ipynb',
        'fb2',
        'muse',
        'opml',
    }
    supported_output_formats: set = {
        'md',
        'html',
        'txt',
        'docx',
        'rst',
        'tex',
        'epub',
        'odt',
        'rtf',
        'org',
        'adoc',
        'pdf',
        'ipynb',
        'textile',
        'pptx',
        'muse',
        'opml',
    }

    # PDF output is rendered in-process by WeasyPrint rather than through
    # Pandoc's --pdf-engine, so that resource fetching is policed by
    # the same data-only URL fetcher used for email PDFs.

    # Pandoc reader and writer format identifiers are not fully symmetric.
    # In particular, `plain` is a writer but not a valid reader in Pandoc 3.x,
    # so `.txt` inputs use the permissive markdown reader instead.
    _pandoc_input_format_map = {
        'md': 'gfm',
        'html': 'html',
        'txt': 'markdown',
        'docx': 'docx',
        'rst': 'rst',
        'tex': 'latex',
        'epub': 'epub',
        'odt': 'odt',
        'rtf': 'rtf',
        'org': 'org',
        'textile': 'textile',
        'adoc': 'asciidoc',
        'pdf': 'pdf',
        'ipynb': 'ipynb',
        'fb2': 'fb2',
        'muse': 'muse',
        'opml': 'opml',
    }
    _pandoc_output_format_map = {
        'md': 'gfm',
        'html': 'html',
        'txt': 'plain',
        'docx': 'docx',
        'rst': 'rst',
        'tex': 'latex',
        'epub': 'epub',
        'odt': 'odt',
        'rtf': 'rtf',
        'org': 'org',
        'textile': 'textile',
        'adoc': 'asciidoc',
        'pdf': 'pdf',
        'ipynb': 'ipynb',
        'fb2': 'fb2',
        'muse': 'muse',
        'opml': 'opml',
        'pptx': 'pptx',
    }

    def __init__(self, input_file: str, output_dir: str, input_type: str, output_type: str):
        """
        Initialize PyPandoc converter.

        Args:
            input_file: Path to the input document file
            output_dir: Directory where the converted file will be saved
            input_type: Input file format (e.g., 'md', 'docx', 'html')
            output_type: Output file format (e.g., 'md', 'docx', 'html')
        """
        super().__init__(input_file, output_dir, input_type, output_type)

    def can_convert(self) -> bool:
        """
        Check if the input file can be converted to the output format.

        Returns:
            True if conversion is possible, False otherwise.
        """
        input_fmt = self.input_type.lower()
        output_fmt = self.output_type.lower()

        if input_fmt not in self.supported_input_formats:
            return False
        if output_fmt not in self.supported_output_formats:
            return False

        return True

    @classmethod
    def get_formats_compatible_with(cls, format_type: str) -> set:
        """
        Get the set of compatible output formats for a given input format.

        Args:
            format_type: The input format to check compatibility for.

        Returns:
            Set of compatible output formats.
        """
        fmt = format_type.lower()
        if fmt not in cls.supported_input_formats:
            return set()
        formats = cls.supported_output_formats - {fmt}
        return formats

    def _get_pandoc_input_format(self, fmt: str) -> str:
        """
        Map our input format name to a Pandoc reader identifier.

        Args:
            fmt: Our internal format name.

        Returns:
            The Pandoc format string.
        """
        return self._pandoc_input_format_map.get(fmt.lower(), fmt.lower())

    def _get_pandoc_output_format(self, fmt: str) -> str:
        """
        Map our output format name to a Pandoc writer identifier.

        Args:
            fmt: Our internal format name.

        Returns:
            The Pandoc format string.
        """
        return self._pandoc_output_format_map.get(fmt.lower(), fmt.lower())

    def _get_pdf_css_path(self) -> str | None:
        """Resolve the CSS stylesheet path to use for PDF output.

        Prefers a user-provided file at ``data/pdf/custom.css`` (easy to
        bind-mount in Docker).  Falls back to the built-in compact default
        when that file is absent.
        """
        settings = get_settings()
        custom_path = getattr(settings, 'pdf_custom_css_path', None)
        if custom_path is not None:
            custom_file = Path(custom_path)
            if custom_file.is_file():
                return str(custom_file.resolve())

        # Fall back to the built-in default compact stylesheet
        default_css = Path(__file__).resolve().parent.parent / 'assets' / 'default-pdf.css'
        if default_css.is_file():
            return str(default_css)
        return None

    def _build_extra_args(self, conversion_input_file: str) -> list[str]:
        extra_args: list[str] = []
        input_dir = str(Path(conversion_input_file).resolve().parent)

        # Confine reader/writer IO to files named on the command line. Without this,
        # include directives in untrusted input (`.. include::`, `#+INCLUDE:`,
        # `\input{}`) read arbitrary local files into the conversion output.
        extra_args.append('--sandbox')

        # Resolve relative resources such as linked images from the source file's directory.
        extra_args.append(f'--resource-path={input_dir}')

        # Org files often contain export options Pandoc does not understand.
        # They are non-fatal and produce noisy stderr, so keep this path quiet.
        if self.input_type.lower() == 'org':
            extra_args.append('--quiet')

        if self.output_type.lower() == 'pdf':
            extra_args.append('--standalone')
            # Inline media from the source container so the renderer never has to
            # resolve an external reference.
            extra_args.append('--embed-resources')

        if self.output_type.lower() in ('html', 'revealjs', 'slidy', 's5', 'dzslides'):
            extra_args.append('--standalone')

        return extra_args

    def _render_pdf(self, conversion_input_file: str, input_pandoc_fmt: str, output_file: str) -> None:
        """Render PDF via Pandoc-generated HTML and in-process WeasyPrint."""
        from weasyprint import HTML

        html_content = pypandoc.convert_file(
            conversion_input_file,
            'html',
            format=input_pandoc_fmt,
            extra_args=self._build_extra_args(conversion_input_file),
        )

        css_path = self._get_pdf_css_path()
        HTML(string=html_content, url_fetcher=make_safe_url_fetcher()).write_pdf(
            output_file,
            stylesheets=[css_path] if css_path else None,
        )

    def _get_temp_dir(self) -> str:
        return str(get_settings().tmp_dir)

    def _is_remote_resource(self, target: str) -> bool:
        return target.startswith(('http://', 'https://'))

    def _resource_exists(self, target: str, input_dir: Path) -> bool:
        if self._is_remote_resource(target):
            return False
        return (input_dir / target).exists()

    def _sanitize_rst_content(self, content: str, input_dir: Path) -> str:
        lines = content.splitlines()
        sanitized: list[str] = []
        index = 0

        while index < len(lines):
            line = lines[index]
            match = re.match(r'^(\s*\.\.\s+image::\s+)(\S+)\s*$', line)
            if not match:
                sanitized.append(line)
                index += 1
                continue

            target = match.group(2)
            if self._resource_exists(target, input_dir):
                sanitized.append(line)
                index += 1
                continue

            index += 1
            while index < len(lines):
                next_line = lines[index]
                if next_line.startswith('   :') or next_line.startswith('      '):
                    index += 1
                    continue
                break

        return '\n'.join(sanitized) + ('\n' if content.endswith('\n') else '')

    def _sanitize_org_content(self, content: str, input_dir: Path) -> str:
        def replace_file_link(match: re.Match[str]) -> str:
            target = match.group(1)
            if self._resource_exists(target, input_dir):
                return match.group(0)
            return ''

        return re.sub(r'\[\[file:([^\]]+)\]\]', replace_file_link, content)

    def _sanitize_markdown_content(self, content: str, input_dir: Path) -> str:
        """Drop image references Pandoc cannot resolve under --sandbox.

        Remote images would otherwise abort the whole conversion for writers
        that embed media (pptx, docx), since the sandbox refuses the fetch.
        The alt text is kept so the document still reads correctly.
        """
        def replace_image(match: re.Match[str]) -> str:
            alt, target = match.group(1), match.group(2).strip()
            # Angle-bracket form: ![alt](<path with spaces>)
            if target.startswith('<') and target.endswith('>'):
                target = target[1:-1]
            # Strip an optional title: ![alt](path "title")
            target = re.split(r'\s+(?=["\'(])', target, maxsplit=1)[0]
            if not target or target.startswith('data:'):
                return match.group(0)
            if self._resource_exists(target, input_dir):
                return match.group(0)
            return alt

        return re.sub(r'!\[([^\]]*)\]\(([^)]*)\)', replace_image, content)

    def _sanitize_muse_content(self, content: str, input_dir: Path) -> str:
        def replace_link(match: re.Match[str]) -> str:
            target = match.group(1)
            label = match.group(2)
            if self._resource_exists(target, input_dir):
                return match.group(0)
            return label or ''

        def replace_bare_image(match: re.Match[str]) -> str:
            target = match.group(1)
            if self._resource_exists(target, input_dir):
                return match.group(0)
            return ''

        content = re.sub(r'\[\[(?!URL:)([^\]\[]+?\.(?:png|jpe?g|gif|svg))\]\[([^\]]*)\]\]', replace_link, content, flags=re.IGNORECASE)
        content = re.sub(r'\[\[(?!URL:)([^\]\[]+?\.(?:png|jpe?g|gif|svg))\]\]', replace_bare_image, content, flags=re.IGNORECASE)
        content = re.sub(r'\[\[URL:(https?://[^\]]+\.(?:png|jpe?g|gif|svg))\]\]', '', content, flags=re.IGNORECASE)
        return content

    def _sanitize_fb2_binary_name(self, binary_id: str, used_names: set[str]) -> str:
        candidate = Path(binary_id.replace('\x00', '')).name
        candidate = re.sub(r'[^A-Za-z0-9._-]+', '_', candidate).strip('._')
        if not candidate:
            candidate = 'binary'

        stem, suffix = os.path.splitext(candidate)
        safe_name = candidate
        counter = 1
        while safe_name in used_names:
            safe_name = f'{stem}_{counter}{suffix}'
            counter += 1

        used_names.add(safe_name)
        return safe_name

    def _prepare_fb2_input(self, input_path: Path) -> tuple[str, list[str]]:
        temp_dir = tempfile.mkdtemp(prefix='transmute-fb2-', dir=self._get_temp_dir())
        temp_input_path = Path(temp_dir) / input_path.name
        shutil.copy2(input_path, temp_input_path)

        tree = DefusedET.parse(temp_input_path)
        root = tree.getroot()
        namespace = {
            'fb2': 'http://www.gribuser.ru/xml/fictionbook/2.0',
            'xlink': 'http://www.w3.org/1999/xlink',
        }
        xlink_href = '{http://www.w3.org/1999/xlink}href'
        binary_name_map: dict[str, str] = {}
        used_names: set[str] = set()

        for binary in root.findall('fb2:binary', namespace):
            binary_id = binary.attrib.get('id')
            if not binary_id or not binary.text:
                continue

            safe_binary_name = self._sanitize_fb2_binary_name(binary_id, used_names)
            binary_name_map[binary_id] = safe_binary_name
            binary.set('id', safe_binary_name)

            binary_path = Path(temp_dir) / safe_binary_name
            try:
                binary_payload = ''.join(binary.text.split())
                binary_path.write_bytes(base64.b64decode(binary_payload, validate=True))
            except (ValueError, binascii.Error):
                continue

        for image in root.findall('.//fb2:image', namespace):
            href = image.attrib.get(xlink_href)
            if not href or not href.startswith('#'):
                continue

            binary_id = href[1:]
            safe_binary_name = binary_name_map.get(binary_id)
            if safe_binary_name:
                image.set(xlink_href, f'#{safe_binary_name}')

        tree.write(temp_input_path, encoding='utf-8', xml_declaration=True)

        return str(temp_input_path), [temp_dir]

    def _prepare_input_file(self) -> tuple[str, list[str]]:
        input_path = Path(self.input_file).resolve()
        input_dir = input_path.parent

        if self.input_type.lower() == 'fb2':
            return self._prepare_fb2_input(input_path)

        if self.input_type.lower() not in {'rst', 'org', 'muse', 'md'}:
            return self.input_file, []

        with open(input_path, 'r', encoding='utf-8') as f:
            content = f.read()

        if self.input_type.lower() == 'rst':
            sanitized = self._sanitize_rst_content(content, input_dir)
        elif self.input_type.lower() == 'org':
            sanitized = self._sanitize_org_content(content, input_dir)
        elif self.input_type.lower() == 'md':
            sanitized = self._sanitize_markdown_content(content, input_dir)
        else:
            sanitized = self._sanitize_muse_content(content, input_dir)

        if sanitized == content:
            return self.input_file, []

        temp_file = tempfile.NamedTemporaryFile(
            mode='w',
            encoding='utf-8',
            suffix=input_path.suffix,
            dir=self._get_temp_dir(),
            delete=False,
        )
        with temp_file:
            temp_file.write(sanitized)

        return temp_file.name, [temp_file.name]

    @contextmanager
    def _pandoc_input(self) -> Iterator[tuple[str, str]]:
        """Provide a prepared input path and its Pandoc reader."""
        path, cleanup_paths = self._prepare_input_file()
        try:
            yield path, self._get_pandoc_input_format(self.input_type)
        finally:
            for cleanup_path in cleanup_paths:
                if os.path.isdir(cleanup_path):
                    shutil.rmtree(cleanup_path, ignore_errors=True)
                elif os.path.exists(cleanup_path):
                    os.unlink(cleanup_path)

    def _write_document(self, source: str, reader: str, output_file: str) -> None:
        self._run_writer(source, reader, output_file)

    def _run_writer(
        self, source: str, reader: str, output_file: str, *writer_args: str,
    ) -> None:
        pypandoc.convert_file(
            source,
            self._get_pandoc_output_format(self.output_type),
            format=reader,
            outputfile=output_file,
            extra_args=[*self._build_extra_args(source), *writer_args],
        )

    def convert(self, overwrite: bool = True, quality: Optional[str] = None) -> list[str]:
        """
        Convert the input document to the output format using pypandoc.

        Args:
            overwrite: Whether to overwrite existing output file (default: True)
            quality: Not applicable for document formats, ignored.

        Returns:
            List containing the path to the converted output file.

        Raises:
            FileNotFoundError: If input file doesn't exist.
            ValueError: If the conversion is not supported.
            RuntimeError: If conversion fails.
        """
        if not self.can_convert():
            raise ValueError(
                f"Conversion from {self.input_type} to {self.output_type} is not supported."
            )

        if not os.path.isfile(self.input_file):
            raise FileNotFoundError(f"Input file not found: {self.input_file}")

        # Generate output filename
        input_filename = Path(self.input_file).stem
        output_file = os.path.join(
            self.output_dir, f"{input_filename}.{self.output_type}"
        )

        # Check if output file exists and overwrite is False
        if not overwrite and os.path.exists(output_file):
            return [output_file]

        try:
            with self._pandoc_input() as (source, reader):
                if self.output_type == 'pdf':
                    self._render_pdf(source, reader, output_file)
                else:
                    self._write_document(source, reader, output_file)

            if not os.path.exists(output_file):
                raise RuntimeError(
                    f"Output file was not created: {output_file}"
                )

            return [output_file]

        except RuntimeError:
            raise
        except Exception as e:
            raise RuntimeError(f"Document conversion failed: {str(e)}")


@contextmanager
def _table_rows(
    stream: TextIO, delimiter: str, *, strict: bool = False,
) -> Iterator[Iterator[list[str]]]:
    # A UTF-8 field cannot contain more characters than the file has bytes.
    # csv's limit is process-wide, so restore it as soon as parsing ends.
    previous = csv.field_size_limit()
    csv.field_size_limit(max(previous, os.fstat(stream.fileno()).st_size))
    try:
        yield csv.reader(stream, delimiter=delimiter, strict=strict)
    finally:
        csv.field_size_limit(previous)


class PandocTableConverter(PyPandocConverter):
    """Keep table readers separate from Pandoc's wider document target list."""

    supported_input_formats = {'csv', 'tsv'}
    supported_output_formats = {'md', 'docx', 'odt', 'epub', 'rst', 'tex'}

    def _write_document(self, source: str, reader: str, output_file: str) -> None:
        if self.output_type in {'odt', 'tex'}:
            self._write_paged_table(source, reader, output_file)
            return

        super()._write_document(source, reader, output_file)
        if self.output_type == 'docx':
            from ._docx_table import fit_docx_table

            fit_docx_table(output_file)

    def _write_paged_table(self, source: str, reader: str, output_file: str) -> None:
        from ._table_layout import TableLayout

        delimiter = '\t' if reader == 'tsv' else ','
        with (
            open(source, encoding='utf-8-sig', newline='') as stream,
            _table_rows(stream, delimiter) as rows,
        ):
            layout = TableLayout.measure(rows)

        table_filter = Path(__file__).resolve().parents[1] / 'assets' / 'table-layout.lua'
        args = [
            f'--lua-filter={table_filter}',
            '--metadata=widths:' + ','.join(map(str, layout.widths)),
        ]
        if not layout.has_header:
            args.append('--metadata=headerless:true')
        if self.output_type == 'tex':
            args.extend([
                '--standalone', '--wrap=none',
                '--variable=geometry:letterpaper,margin=0.5in',
                r'--variable=header-includes:\setlength{\tabcolsep}{3pt}\renewcommand{\arraystretch}{1.15}',
            ])
            if layout.landscape:
                args.append('--variable=geometry:landscape')

        self._run_writer(source, reader, output_file, *args)
        if self.output_type == 'odt':
            from ._odt_table import fit_odt_table

            fit_odt_table(output_file, landscape=layout.landscape)

    @classmethod
    def can_register(cls) -> bool:
        try:
            readers, _ = pypandoc.get_pandoc_formats()
        except (OSError, RuntimeError):
            return False
        return cls.supported_input_formats.issubset(readers)

    @contextmanager
    def _pandoc_input(self) -> Iterator[tuple[str, str]]:
        with open(self.input_file, encoding='utf-8-sig', newline='') as source:
            if not any(line.strip() for line in source):
                raise RuntimeError("The table is empty.")
            source.seek(0)
            if self.input_type == 'csv' or not any('"' in line for line in source):
                yield self.input_file, self.input_type
                return

            # Pandoc's TSV reader splits even quoted tabs and newlines.
            # Stream quoted TSV records through its quote-aware CSV reader.
            source.seek(0)
            with tempfile.TemporaryDirectory(dir=self._get_temp_dir()) as tmp:
                path = Path(tmp) / 'table.csv'
                with (
                    path.open('w', encoding='utf-8', newline='') as target,
                    _table_rows(source, '\t', strict=True) as rows,
                ):
                    csv.writer(target).writerows(rows)
                yield str(path), 'csv'
