import subprocess  # nosec B404

from . import _libreoffice


class LegacyWordConverter(_libreoffice.StagedOfficeConverter):
    """Read binary Word documents with LibreOffice Writer."""

    supported_input_formats = {'doc'}
    supported_output_formats = {'docx', 'odt', 'pdf', 'txt'}

    @classmethod
    def can_register(cls) -> bool:
        return _libreoffice.writer_available()

    def _export(self, tmp: str) -> str:
        # Force the Word reader so malformed files cannot fall back to plain text.
        try:
            return _libreoffice.run_soffice(
                self.input_file, tmp, self.output_type, input_filter='MS Word 97',
            )
        except (subprocess.SubprocessError, RuntimeError) as exc:
            raise RuntimeError("LibreOffice could not convert this Word document.") from exc
