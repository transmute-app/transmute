"""Render a shard's pytest results for the Actions summary and weekly issue."""

import json
import os
import re
from html import escape
from pathlib import Path
from xml.etree import ElementTree


def failure_reason(message: str) -> str:
    first, _, details = message.strip().partition("\n")
    if "ffmpeg version" not in first.lower():
        return first

    # The first diagnostic usually explains the cause. Later messages often
    # just say the encoder failed to open or no output was written.
    for line in details.splitlines():
        if line.lstrip().startswith(("configuration:", "Input #", "Output #", "Stream #")):
            continue
        if re.search(
            r"\b(error|failed|invalid|unsupported|does not support|not supported|"
            r"cannot|could not|unable|unknown|not found|no such|permission denied)\b",
            line, re.IGNORECASE,
        ):
            return re.sub(r"^\[([^\]]+) @ 0x[\da-f]+\]\s*", r"\1: ", line.strip())
    return "FFmpeg failed. Check the job logs."


def job_details(suite: ElementTree.Element) -> str:
    skipped = []
    timings = []
    for case in suite.iter("testcase"):
        name = escape(case.get("name", "Unknown test"))
        skip = case.find("skipped")
        if skip is not None:
            reason = skip.get("message") or skip.text or "No reason provided"
            skipped.append(f"- <code>{name}</code> — <code>{escape(reason)}</code>")
        elif "time" in case.attrib:
            timings.append((float(case.attrib["time"]), name))

    lines = []
    if skipped:
        lines.extend(["", "#### Skipped tests", "", *skipped])
    if timings:
        lines.extend(["", "#### Slowest tests", ""])
        for seconds, name in sorted(timings, reverse=True)[:10]:
            lines.append(f"- {seconds:.2f}s — <code>{name}</code>")
    return "\n".join(lines) + "\n"


def summarize(report: Path, shard: str, *, timings_path: Path | None = None) -> tuple[str, str]:
    """Return the weekly issue text and extra details for the Actions job."""
    heading = f"### {shard}\n\n"
    try:
        root = ElementTree.parse(report)
    except (FileNotFoundError, ElementTree.ParseError):
        return heading + "No complete pytest report. Check the job logs.\n", ""

    suite = root.find("testsuite")
    if suite is None or not int(suite.attrib["tests"]):
        return heading + "Pytest reported no tests. Check the job logs.\n", ""

    failed = int(suite.attrib["failures"])
    errors = int(suite.attrib["errors"])
    skipped = int(suite.attrib["skipped"])
    if timings_path is not None and not (failed or errors):
        durations = {
            case.attrib["name"]: float(case.attrib["time"])
            for case in suite.iter("testcase")
            if "time" in case.attrib and case.find("skipped") is None
        }
        timings_path.write_text(json.dumps(durations), encoding="utf-8")
    passed = int(suite.attrib["tests"]) - failed - errors - skipped
    error_label = "error" if errors == 1 else "errors"
    counts = f"**{passed} passed · {failed} failed · {errors} {error_label} · {skipped} skipped**"
    lines = [heading + counts, ""]
    for case in suite.iter("testcase"):
        for problem in case:
            if problem.tag not in {"failure", "error"}:
                continue
            name = case.get("name") or case.get("classname", "Collection error")
            message = problem.get("message") or problem.text or problem.tag
            reason = failure_reason(message)
            if len(reason) > 300:
                reason = reason[:297] + "..."
            lines.append(f"- <code>{escape(name)}</code> — <code>{escape(reason)}</code>")

            # Also surface the failure on the individual job, outside the run summary.
            annotation = f"{name} — {reason}".replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print(f"::error::{annotation}")

    return "\n".join(lines) + "\n", job_details(suite)


if __name__ == "__main__":
    directory = Path(os.environ["RUNNER_TEMP"]) / "extended-tests"
    directory.mkdir(exist_ok=True)
    shard = f"{os.environ['GITHUB_JOB'].capitalize()} ({os.environ['SHARD']}/{os.environ['TOTAL']})"
    summary, details = summarize(directory / "results.xml", shard, timings_path=directory / "timings.json")
    (directory / "summary.md").write_text(summary, encoding="utf-8")
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as output:
        output.write(summary + details)
