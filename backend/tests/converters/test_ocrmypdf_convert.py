from pathlib import Path

from converters import ocrmypdf_convert
from core.settings import Settings


def test_pdfa_bounds_ocr_parallelism_on_both_attempts(tmp_path, monkeypatch):
    monkeypatch.delenv("OCRMYPDF_JOBS", raising=False)
    settings = Settings(data_dir=tmp_path, _env_file=None)
    assert settings.ocrmypdf_jobs == 1
    monkeypatch.setenv("OCRMYPDF_JOBS", "2")
    settings = Settings(data_dir=tmp_path, _env_file=None)
    monkeypatch.setattr(ocrmypdf_convert, "get_settings", lambda: settings)
    calls = []

    def ocr(source, output, **options):
        calls.append(options["jobs"])
        if options.get("skip_text"):
            raise ocrmypdf_convert.ocrmypdf.exceptions.PriorOcrFoundError()
        Path(output).touch()

    monkeypatch.setattr(ocrmypdf_convert.ocrmypdf, "ocr", ocr)
    monkeypatch.setattr(ocrmypdf_convert.ocrmypdf, "configure_logging", lambda *a, **kw: None)
    source = settings.upload_dir / "input.pdf"
    source.touch()
    converter = ocrmypdf_convert.OCRmyPDFConverter(str(source), str(settings.output_dir), "pdf", "pdf/a")
    converter.convert()
    assert calls == [2, 2]
