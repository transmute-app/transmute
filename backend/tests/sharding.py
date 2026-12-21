"""Assign each extended test to one shard using the last successful run."""

import json
from pathlib import Path


def shard_assignments(names: list[str], total: int, timings: Path | None) -> list[int]:
    """Return one-based shard numbers in collection order."""
    history = {}
    if timings is not None:
        try:
            history = json.loads(timings.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"Cannot load shard timings from {timings}: {exc}. Using round-robin.")

    known = {}
    if isinstance(history, dict):
        for name in names:
            seconds = history.get(name)
            if type(seconds) in (float, int) and 0 < seconds < 86400:
                known[name] = seconds

    if not known:
        return [index % total + 1 for index in range(len(names))]

    # Longest processing time first. Keep ties deterministic and execute
    # each shard in original collection order. New tests get the mean cost.
    average = sum(known.values()) / len(known)
    weights = [known.get(name, average) for name in names]
    loads = [0.0] * total
    assignments = [0] * len(names)
    for index in sorted(range(len(names)), key=weights.__getitem__, reverse=True):
        shard = min(range(total), key=loads.__getitem__)
        assignments[index] = shard + 1
        loads[shard] += weights[index]

    print(f"Balanced {len(names)} tests using {len(known)} historical durations")
    return assignments
