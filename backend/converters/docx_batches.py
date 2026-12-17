"""Render successive pdf2docx page ranges into a single Word document."""
import gc
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from docx import Document
from docx.image.image import Image
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part

if TYPE_CHECKING:
    from pdf2docx.font.Fonts import Fonts


class _DiskImage(Part):
    """The DOCX package writer reads each part's blob once when saving."""

    def __init__(self, path: Path, content_type: str):
        super().__init__(PackURI(f"/word/media/{path.name}"), content_type)
        self.path = path

    @property
    def blob(self) -> bytes:
        return self.path.read_bytes()


def _spool_images(document, directory: Path) -> None:
    # python-docx normally retains every image's bytes in the document until
    # save(). Override only this document's image lookup, keeping its native
    # relationship and drawing ID management across all batches.
    part = document.part
    relationships: dict[bytes, str] = {}

    def get_or_add_image(image_descriptor):
        image = Image.from_file(image_descriptor)
        key = sha256(image.blob).digest()
        if key not in relationships:
            path = directory / f"image{len(relationships) + 1}.{image.ext}"
            path.write_bytes(image.blob)
            relationships[key] = part.relate_to(_DiskImage(path, image.content_type), RT.IMAGE)
        return relationships[key], image

    part.get_or_add_image = get_or_add_image


def _append_batch(pdf, document, start: int, end: int, fonts: "Fonts", options: dict) -> None:
    from pdf2docx.page.Page import Page
    from pdf2docx.page.RawPageFactory import RawPageFactory

    # pdf2docx 0.5.13's Converter.parse builds every Page and scans every font
    # even for a range. Use its page-level steps with one font map per document.
    for index in range(start, end):
        raw = RawPageFactory.create(page_engine=pdf[index], backend="PyMuPDF")
        raw.restore(**options)
        raw.clean_up(**options)
        raw.process_font(fonts)
        raw.margin = raw.calculate_margin(**options)
        page = Page(id=index, skip_parsing=False, width=raw.width, height=raw.height, margin=raw.margin)
        page.float_images.extend(raw.blocks.floating_image_blocks)
        page.sections.extend(raw.parse_section(**options))
        page.parse(**options)
        if not page.finalized:
            raise RuntimeError(f"Could not parse PDF page {index + 1}")
        page.make_docx(document)
        # pdf2docx tests for a paragraph to decide whether the next page needs
        # a new section. A blank first page would otherwise be overwritten.
        if index == 0 and not document.paragraphs:
            document.add_paragraph()


def convert_batches(converter, output: Path, batch_size: int) -> None:
    from pdf2docx.font.Fonts import Fonts

    pdf = converter.fitz_doc
    if pdf.needs_pass:
        converter.load_pages()  # Apply pdf2docx's normal password check before reading fonts.
    page_count = len(pdf)
    fonts = Fonts.extract(pdf)
    options = dict(converter.default_settings, raw_exceptions=True)
    with TemporaryDirectory(dir=output.parent) as scratch:
        directory = Path(scratch)
        document = Document()
        _spool_images(document, directory)
        for start in range(0, page_count, batch_size):
            end = min(start + batch_size, page_count)
            _append_batch(pdf, document, start, end, fonts, options)
            # Layout objects have cyclic parent links holding large bitmaps.
            gc.collect()

        staged = directory / output.name
        document.save(str(staged))
        staged.replace(output)
