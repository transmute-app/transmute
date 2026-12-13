"""Check how pytest failures appear in the weekly issue and job annotations."""

import runpy
from html import escape
from pathlib import Path
from xml.etree import ElementTree

import pytest


@pytest.mark.parametrize(("message", "expected"), [
    (
        "RuntimeError: FFmpeg conversion failed: ffmpeg version 7.1.6\n"
        "  Stream #0:0: Video: webp, yuv420p(tv, bt470bg/unknown/unknown)\n"
        "[mpeg1video @ 0xabcd] MPEG-1 video does not support resolutions above 4095x4095\n"
        "[vost#0:0 @ 0x1234] Error while opening encoder\nConversion failed!",
        "mpeg1video: MPEG-1 video does not support resolutions above 4095x4095",
    ),
    (
        "RuntimeError: FFmpeg compression failed: ffmpeg version 7.1.6\n"
        "Unknown encoder 'libx264'",
        "Unknown encoder 'libx264'",
    ),
    ("AssertionError: empty output\nmore details", "AssertionError: empty output"),
])
def test_failure_summary(tmp_path, capsys, message, expected):
    script = Path(__file__).resolve().parents[2] / ".github/scripts/extended_test_summary.py"
    summarize = runpy.run_path(str(script))["summarize"]
    root = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(root, "testsuite", tests="1", failures="1", errors="0", skipped="0")
    case = ElementTree.SubElement(suite, "testcase", name="example")
    ElementTree.SubElement(case, "failure", message=message)
    report = tmp_path / "report.xml"
    ElementTree.ElementTree(root).write(report)

    summary = summarize(report, "Conversions (1/8)")

    assert escape(expected) in summary
    assert "ffmpeg version" not in summary
    assert capsys.readouterr().out.strip() == f"::error::example — {expected}"
