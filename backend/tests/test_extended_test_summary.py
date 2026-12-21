"""Check how pytest failures appear in the weekly issue and job annotations."""

import json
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

    summary, _ = summarize(report, "Conversions (1/14)")

    assert escape(expected) in summary
    assert "ffmpeg version" not in summary
    assert capsys.readouterr().out.strip() == f"::error::example — {expected}"


def test_job_details_include_reasons_and_ten_slowest_executed_tests(tmp_path, capsys):
    script = Path(__file__).resolve().parents[2] / ".github/scripts/extended_test_summary.py"
    summarize = runpy.run_path(str(script))["summarize"]
    root = ElementTree.Element("testsuites")
    suite = ElementTree.SubElement(root, "testsuite", tests="12", failures="0", errors="0", skipped="1")
    for seconds in range(1, 12):
        ElementTree.SubElement(suite, "testcase", name=f"case<{seconds}>", time=str(seconds))
    case = ElementTree.SubElement(suite, "testcase", name="pdf->cbz", time="99")
    ElementTree.SubElement(case, "skipped", message="No images & no pages")
    report = tmp_path / "report.xml"
    ElementTree.ElementTree(root).write(report)

    history = tmp_path / "timings.json"
    issue, details = summarize(report, "Conversions (1/14)", timings_path=history)
    assert json.loads(history.read_text()) == {f"case<{n}>": n for n in range(1, 12)}
    assert "pdf-&gt;cbz" in details and "No images &amp; no pages" in details
    timings = details.split("#### Slowest tests")[1].strip().splitlines()
    assert timings == [
        f"- {seconds}.00s — <code>case&lt;{seconds}&gt;</code>" for seconds in range(11, 1, -1)
    ]
    assert "11 passed" in issue and "1 skipped" in issue
    assert "Slowest tests" not in issue and "pdf-" not in issue
    assert not capsys.readouterr().out
