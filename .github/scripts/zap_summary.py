"""Review ZAP's traditional JSON report without publishing response evidence."""

import json
import sys
from collections import Counter
from html import escape
from pathlib import Path


ORIGIN = "http://app:3313"
# Keep existing medium alerts visible. Remove entries as the headers and
# ReDoc assets are fixed. More instances on the same page also fail.
KNOWN_MEDIUM = {
    "10038-1": {"/": 1, "/api/docs": 1},  # Missing CSP
    "10020-1": {"/": 1, "/api/docs": 1},  # Missing framing protection
    "90003": {"/api/docs": 2},  # Missing subresource integrity
}


def review(report: dict) -> bool:
    (site,) = report["site"]
    if site["@name"] != ORIGIN:
        raise ValueError("Unexpected ZAP target")

    print("### Passive DAST (ZAP)\n")
    if not site["alerts"]:
        print("No passive alerts.")
        return True

    print("| Risk (confidence) | Alert | Paths (instances) | Result |")
    print("| --- | --- | --- | --- |")
    passed = True
    for alert in site["alerts"]:
        risk = int(alert["riskcode"])
        ref = alert["alertRef"]
        paths = Counter(item["uri"].removeprefix(ORIGIN) for item in alert["instances"])
        if risk < 2:
            result = "Advisory"
        elif risk == 2 and paths and paths <= Counter(KNOWN_MEDIUM.get(ref, {})):
            result = "Known"
        else:
            result = "**Fail**"
            passed = False
        locations = ", ".join(
            f"<code>{escape(path)}</code> ({n})" for path, n in sorted(paths.items())
        )
        label = f'{escape(alert["name"])} ({escape(ref)})'
        print(f'| {escape(alert["riskdesc"])} | {label} | {locations} | {result} |')
    return passed


if __name__ == "__main__":
    if not review(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))):
        sys.exit("High or unexpected medium ZAP alert. See the scan summary.")
