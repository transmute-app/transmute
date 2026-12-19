"""Load individual converters on demand in isolated job processes."""
from importlib import import_module
import os
import sys

if sys.platform == 'darwin':
    # Homebrew installs Cairo and Pango to paths not searched by default.
    # Setting DYLD_LIBRARY_PATH before the first ctypes load is enough.
    _brew_lib = '/opt/homebrew/lib' if os.path.exists('/opt/homebrew') else '/usr/local/lib'
    os.environ.setdefault('DYLD_LIBRARY_PATH', '')
    if _brew_lib not in os.environ['DYLD_LIBRARY_PATH']:
        os.environ['DYLD_LIBRARY_PATH'] = f"{_brew_lib}:{os.environ['DYLD_LIBRARY_PATH']}"

_MODULES = {
    "FFmpegConverter": ".ffmpeg_convert",
    "AdditionalAudioInputConverter": ".audio_input_convert",
    "OggAudioInputConverter": ".ffmpeg_convert",
    "OggAudioOutputConverter": ".ffmpeg_convert",
    "RasterToSVGConverter": ".raster_to_svg_convert",
    "PillowConverter": ".pillow_convert",
    "PandasConverter": ".pandas_convert",
    "SpreadsheetPDFConverter": ".spreadsheet_pdf_convert",
    "DrawioConverter": ".drawio_convert",
    "PyPandocConverter": ".pypandoc_convert",
    "PandocTableConverter": ".pypandoc_convert",
    "PyMuPDFConverter": ".pymupdf_convert",
    "PDF2DOCXConverter": ".pdf2docx_convert",
    "PySubs2Converter": ".pysubs2_convert",
    "FonttoolsConverter": ".fonttools_convert",
    "LibreOfficeConverter": ".libreoffice_convert",
    "LegacyWordConverter": ".legacy_word_convert",
    "IWorkConverter": ".iwork_convert",
    "EmailConverter": ".email_convert",
    "ConverterInterface": ".converter_interface",
    "ArchiveConverter": ".archive_convert",
    "CalibreConverter": ".calibre_convert",
    "CalibreComicConverter": ".calibre_convert",
    "CalibreDocumentConverter": ".calibre_convert",
    "KindleDocumentConverter": ".calibre_convert",
    "OCRmyPDFConverter": ".ocrmypdf_convert",
    "VectorConverter": ".inkscape_convert",
    "CBZConverter": ".cbz_convert",
    "PKCS7Converter": ".pkcs7_convert",
    "RenameConverter": ".rename_converter",
    "TGSConverter": ".tgs_convert",
    "TGSExportConverter": ".tgs_export_convert",
    "TelegramWebMConverter": ".telegram_webm_convert",
    "EzdxfConverter": ".ezdxf_convert",
    "AssimpConverter": ".assimp_convert",
    "TrimeshConverter": ".trimesh_convert",
    "MeshRenderConverter": ".mesh_render_convert",
}

__all__ = list(_MODULES)


def __dir__():
    # The API registry discovers all available classes via inspect.getmembers.
    return sorted(set(globals()) | set(__all__))


def __getattr__(name):
    if name not in _MODULES:
        raise AttributeError(name)
    cls = getattr(import_module(_MODULES[name], __name__), name)
    globals()[name] = cls
    return cls
