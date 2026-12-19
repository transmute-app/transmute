"""Review ZAP's traditional JSON report without publishing response evidence."""

import json
import sys
from collections import Counter
from html import escape
from pathlib import Path


ORIGIN = "http://app:3313"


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
        sys.exit("High or medium ZAP alert. See the scan summary.")
