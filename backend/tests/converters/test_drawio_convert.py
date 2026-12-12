from pathlib import Path

import pytest

from converters.drawio_convert import DrawioConverter


@pytest.mark.parametrize("format_name", ["png", "svg", "pdf", "jpeg"])
def test_drawio_exports_first_page(monkeypatch, safe_path_test_settings, format_name):
    source = safe_path_test_settings.upload_dir / ("a" * 32 + ".drawio")
    source.write_text("<mxfile/>")
    output = safe_path_test_settings.output_dir / f"{source.stem}.{format_name}"
    commands = []

    def run(cmd, **kwargs):
        commands.append(cmd)
        Path(cmd[cmd.index("-o") + 1]).touch()

    monkeypatch.setattr("converters.drawio_convert.subprocess.run", run)
    converter = DrawioConverter(str(source), str(output.parent), "drawio", format_name)
    assert converter.convert() == [str(output)]
    cmd, = commands
    assert "-x" in cmd
    assert not {"-p", "--page-index", "-a", "--all-pages"}.intersection(cmd)
