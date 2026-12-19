# Converters

This package contains the concrete file conversion implementations used by Transmute.

## Purpose

- Define converter classes for each supported toolchain or format family.
- Normalize conversion behavior behind a common interface.
- Expose converter classes for automatic discovery by the registry.

## Contents

- `converter_interface.py`: base contract for all converter implementations.
- `*_convert.py`: concrete converters backed by tools such as FFmpeg, Pillow, Pandas, LibreOffice, PyMuPDF, and others.
- `__init__.py`: re-exports converter classes so the registry can inspect the package and auto-register supported converters.

## How To Work In This Folder

- Implement new converters as subclasses of `ConverterInterface`.
- Define `supported_input_formats` and `supported_output_formats` on each converter class.
- Override `can_register()` when a converter depends on a non-Python binary or optional runtime dependency.
- Keep conversion logic inside the converter class rather than branching on tool type elsewhere in the app.

## Practical Guidelines

- Make the converter responsible for filesystem output creation under the provided output directory.
- Normalize formats using the interface's existing alias handling instead of duplicating extension mapping logic.
- Return a list of produced output paths from `convert()`, even when the converter usually emits one file.
- Avoid importing the registry from converter modules to prevent circular dependencies.
- If a converter has unusual limitations, encode them in `can_convert()` or `get_formats_compatible_with()`.

## 3D models

`AssimpConverter` converts between DirectX (`.x`), FBX, COLLADA (`.dae`), 3DS
and glTF 2.0. It also converts these formats to and from OBJ, STL, PLY and GLB,
and accepts OFF and 3MF as inputs. `TrimeshConverter` continues to handle
conversions between the existing mesh formats.

Upload a single model with its geometry embedded. For glTF, use a data URI
for the buffer or upload a GLB. The converter embeds the buffer in glTF
downloads. Separate texture files are not bundled.

DirectX to FBX conversion produces binary FBX. Check the model's position
and animation playback in the target application. Assimp can drop offsets
from the root node, shorten animation clips or fail to export some rigs.

The Docker image includes Assimp. For local development, install
`assimp-utils` on Debian or run `brew install assimp` on macOS. The converter
requires `setpriv` with Landlock support on Linux or `sandbox-exec` on macOS.

Run `python3 -m pytest backend/tests/converters/test_all_conversions.py -k AssimpConverter`
with Assimp installed to exercise the sample files.

## Typical Workflow

1. Create a new `*_convert.py` module with a `ConverterInterface` subclass.
2. Add the class to `__init__.py` so registry auto-discovery can see it.
3. Implement `can_convert()` and `convert()`.
4. Implement `can_register()` if external binaries or optional libraries are required.
5. Add tests for the new format mapping or conversion behavior where feasible.

## Spreadsheets to PDF

`SpreadsheetPDFConverter` uses LibreOffice Calc to print XLSX, XLS, ODS, CSV
and TSV files. Pandas continues to handle data exports. CSV and TSV use
explicit comma and tab separators, UTF-8 and double quotes. Calc imports
every field as text to preserve leading zeros and leave formulas unevaluated.

Calc writes a temporary flat OpenDocument spreadsheet so the converter can
adjust print styles without changing the uploaded file. By default, sheets
fit one A3 landscape page across and as many pages down as needed. Explicit
workbook scaling takes precedence. Normal printing respects hidden sheets
and print ranges. Extremely wide tables may still need zooming.

The Docker image includes Calc. Run
`python3 -m pytest backend/tests/converters/test_spreadsheet_pdf.py`
to check PDF contents and pagination.

## CSV and TSV to document tables

`PandocTableConverter` uses Pandoc's CSV and TSV readers for Markdown, DOCX,
ODT, EPUB, RST and TeX. The first row supplies the column headings. Keeping
these targets on a separate converter leaves HTML and other data exports
with Pandas and PDF with Calc.

Pandoc splits TSV fields at literal tabs and newlines even inside quotes.
For quoted TSV, the converter streams the records into a temporary CSV so
each field stays in one cell. Pandoc can render tabs inside cells as spaces.
Markdown uses pipe tables for simple rows and embedded HTML for multiline
cells.

Run `python3 -m pytest backend/tests/converters/test_pandoc_tables.py`
to check routing and table contents.

## Raster images to SVG

`RasterToSVGConverter` traces PNG, JPEG, WebP, BMP, TIFF and GIF into standalone
SVG paths with VTracer. It uses the first animation frame or TIFF page, honors
EXIF orientation and keeps the original canvas dimensions. Transparent regions
become cutouts. Partial opacity uses a separate vector mask.

Tracing works best on logos and illustrations. To keep complex photos manageable,
the converter samples up to 1,024 pixels on the longest edge and uses up to
64 colors. It rejects fully transparent images and traces over 5,000 paths.
These limits are independent of the Telegram sticker settings.

## Experimental Telegram sticker exports

Choose `tgs` or `telegram-webm` for simple static SVG, PNG, GIF, WebP, MP4 or WebM.
Clips longer than three seconds are rejected. Static inputs hold for one second.
TGS converts SVG directly and traces raster drawings on a 512 × 512, 60 fps timeline.
Detailed clips may lose colors, shapes or frames to meet the 64 KiB compressed limit.
The exporter rejects substantial partial transparency and unsupported SVG effects.
Local validation does not guarantee acceptance by Telegram.

For eligible TGS failures, the job response includes `fallback_format` so the user
can select `telegram-webm` and submit a new job with the original file. This preset
writes a silent VP9 `.webm` at up to 30 fps and 256 KiB. Ordinary `webm` conversion
and existing TGS input conversions remain independent.

## Comics to reader formats

`CalibreComicConverter` converts CBR, CBZ and CB7 to EPUB, AZW3, MOBI and
KEPUB. Calibre orders pages by filename. Number the cover first, followed
by the story pages. The converter uses `ebook-meta` for the cover and
disables comic image processing to keep color and landscape spreads.
Kindle writers can still recompress images. A single-page Kindle book
uses that page for both the cover and the body.

Calibre selects its writer by the final extension. Transmute generates
Kobo markup with the KEPUB writer and returns a `.kepub.epub` download.
Run `python3 -m pytest backend/tests/converters/test_reader_formats.py`
with the Docker image's Calibre installation to check the book contents.

## Documents to reader formats

`CalibreDocumentConverter` exports DOCX, ODT, RTF, HTML and TXT to AZW3,
MOBI and KEPUB. Pandoc continues to handle DOCX to EPUB. The converter
reads TXT as plain text and treats HTML as a single document. Embed images
in the file because neighboring uploads and linked HTML pages are excluded.
Calibre uses the document's metadata when available and can reflow text,
tables and images for the reader.

## Kindle books to editable documents

`KindleDocumentConverter` uses Calibre to export unprotected MOBI and AZW3
books to DOCX or UTF-8 TXT. Choose DOCX for formatting and embedded images.
The DOCX export trims empty paragraphs at chapter boundaries and repairs
contents links where line breaks joined words. Plain text keeps indentation
and limits paragraph gaps to one blank line. Readers need fonts for the
scripts in the book. DRM-protected books are unsupported.

## Legacy Word documents

`LegacyWordConverter` uses LibreOffice Writer's Word 97–2003 import filter
for binary DOC files. Choose DOCX or ODT for editing, PDF for pagination,
or TXT for plain text. Renaming another file to `.doc` does not convert it
to Word format. Run `python3 -m pytest backend/tests/converters/test_legacy_word.py`
to check tables, page breaks and Unicode.

## Ogg audio

For `.ogg` uploads, `OggAudioInputConverter` uses ffprobe to confirm an Ogg
container with audio and no video. Embedded cover art is allowed. Choose MP3,
WAV, FLAC, M4A or Opus. For Ogg video, use the existing `.ogv` route.

`OggAudioOutputConverter` encodes MP3, WAV and FLAC as Vorbis audio in an
`.ogg` file. It requires FFmpeg with libvorbis. The existing `.oga` and
`.ogv` conversions remain separate.

Run `python3 -m pytest backend/tests/converters/test_ogg_audio.py` to check
the format choices, stream detection, codecs and duration.

## Additional audio inputs

`AdditionalAudioInputConverter` accepts AMR, APE, AU, CAF, DSF, DTS,
E-AC-3 (`.eac3`), TTA and WavPack (`.wv`). It uses ffprobe to check that the
container matches the extension and FFmpeg can decode the first audio stream.
Embedded cover art is allowed.

Choose WAV or FLAC to keep surround sound. WAV supports up to 32-bit PCM,
including floating-point audio. The Docker build encodes FLAC at up to 24 bits.
FFmpeg converts DSF to PCM and resamples rates above 655,350 Hz to 352,800 Hz
for FLAC. MP3 keeps mono and stereo audio and mixes surround sound to stereo.

Run `python3 -m pytest backend/tests/converters/test_audio_input.py` to check
all 27 conversions. The samples use different tones per channel so the tests
can detect swapped channels as well as changes in duration or layout.

## Outlook messages to EML

Choose EML for an Outlook MSG email to keep its headers, plain text and HTML
bodies, inline images and file attachments together. Embedded Outlook emails
become named EML attachments. Outlook contacts and calendar items are unsupported.

`EmailConverter` uses `extract-msg` to reconstruct the MIME message. It keeps
image references in the HTML and writes the image bytes as related MIME parts.
The original wire encoding and digital signatures may not survive reconstruction.

Run `python3 -m pytest backend/tests/converters/test_email_convert.py` to reopen
the exported messages and compare their contents with the MSG samples.
