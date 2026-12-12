import os
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("bash"), reason="Docker entrypoint requires Bash")
@pytest.mark.parametrize("ready", [True, False])
def test_entrypoint_requires_a_ready_display(tmp_path, ready):
    # Simulate Xvfb finding a free display after a restart, or failing to start.
    xvfb = tmp_path / "Xvfb"
    xvfb.write_text("#!/bin/sh\n" + ("echo 42\nexec sleep 5\n" if ready else "exit 1\n"))
    xvfb.chmod(0o755)
    app = tmp_path / "python"
    app.write_text('#!/bin/sh\necho "$DISPLAY" > app-display\n')
    app.chmod(0o755)
    entrypoint = Path(__file__).resolve().parents[2] / "docker" / "entrypoint.sh"
    result = subprocess.run(
        ["bash", str(entrypoint)], cwd=tmp_path, timeout=10,
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
    )
    if ready:
        assert result.returncode == 0
        assert (tmp_path / "app-display").read_text().strip() == ":42"
    else:
        assert result.returncode != 0
        assert not (tmp_path / "app-display").exists()
