"""Link both sides of new jscpd matches in the Actions job summary."""

import json
import os
from html import escape
from pathlib import Path
from urllib.parse import quote


def source_link(blob_url: str, fragment: dict) -> str:
    path = fragment["name"]
    start, end = fragment["start"], fragment["end"]
    url = f"{blob_url}/{quote(path)}#L{start}-L{end}"
    label = f"{escape(path)}:{start}–{end}"
    return f'<a href="{url}"><code>{label}</code></a>'


def summarize(matches: list[dict], blob_url: str) -> str:
    lines = ["### New code duplication", ""]
    if not matches:
        return "\n".join(lines + ["No new matches found."])

    lines.extend([
        f"**{len(matches)} potential {'match' if len(matches) == 1 else 'matches'}** "
        "· Advisory only. Review whether the implementations should share code.",
        "",
        "<table><tr><th>Match</th><th>Location</th><th>Also found in</th></tr>",
    ])
    for match in matches[:50]:
        kind = "Exact" if match["kind"] == "exact" else f'{match["similarity"]:.0%} similar'
        first = source_link(blob_url, match["firstFile"])
        second = source_link(blob_url, match["secondFile"])
        lines.append(f"<tr><td>{kind}</td><td>{first}</td><td>{second}</td></tr>")
    lines.append("</table>")
    if len(matches) > 50:
        lines.append("\nShowing the first 50 matches. See the job log for the full list.")
    return "\n".join(lines)


if __name__ == "__main__":
    report = Path(os.environ["RUNNER_TEMP"]) / "duplication" / "jscpd-report.json"
    matches = json.loads(report.read_text(encoding="utf-8"))["duplicates"]
    repo = f'{os.environ["GITHUB_SERVER_URL"]}/{os.environ["GITHUB_REPOSITORY"]}'
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as output:
        print(summarize(matches, f'{repo}/blob/{os.environ["GITHUB_SHA"]}'), file=output)
    if matches:
        print("::warning::Potential code duplication found. See the job summary for both locations.")
