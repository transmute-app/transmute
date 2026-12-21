"""Assign each extended test to one shard using the last successful run."""

import json
import math
from pathlib import Path


def _weights(names: list[str], timings: Path | None) -> list[float]:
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
        return []

    average = sum(known.values()) / len(known)
    print(f"Balanced {len(names)} tests using {len(known)} historical durations")
    return [known.get(name, average) for name in names]


def plan_shards(names: list[str], limit: int, timings: Path | None) -> dict[str, int]:
    """Aim for four minutes per shard. Without history, split by case count."""
    if not names or len(set(names)) != len(names):
        raise ValueError("Expected unique extended test names and at least one case")
    weights = _weights(names, timings)
    estimate = sum(weights) / 240 if weights else len(names) / 50
    total = min(limit, len(names), max(1, math.ceil(estimate)))
    return dict(zip(names, _assign(len(names), total, weights), strict=True))


def shard_assignments(names: list[str], total: int, timings: Path | None) -> list[int]:
    """Return one-based shard numbers in collection order."""
    return _assign(len(names), total, _weights(names, timings))


def _assign(count: int, total: int, weights: list[float]) -> list[int]:
    if not weights:
        return [index % total + 1 for index in range(count)]

    # Longest processing time first. Keep ties deterministic and execute
    # each shard in original collection order.
    loads = [0.0] * total
    assignments = [0] * count
    for index in sorted(range(count), key=weights.__getitem__, reverse=True):
        shard = min(range(total), key=loads.__getitem__)
        assignments[index] = shard + 1
        loads[shard] += weights[index]

    return assignments
