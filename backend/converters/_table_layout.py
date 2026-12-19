"""Measure delimited tables for fixed-page document writers."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import chain
from unicodedata import east_asian_width


@dataclass
class TableLayout:
    widths: list[int]
    has_header: bool

    @property
    def landscape(self) -> bool:
        # Letter with half-inch margins, measured in points.
        return sum(self.widths) > 7.5 * 72

    @classmethod
    def measure(cls, rows: Iterable[Sequence[str]]) -> 'TableLayout':
        records = (row for row in rows if row)
        first = next(records, None)
        if not first:
            raise ValueError("The table is empty.")

        # Pandoc assumes the first record contains labels. Avoid repeating
        # a primarily numeric data record on each printed page.
        numeric = [bool(re.fullmatch(r'[+-]?\d+(?:[.,]\d+)?', value.strip())) for value in first]
        has_header = not (numeric[0] and sum(numeric) > len(first) / 2)

        # Match Pandoc's column count. Bound the influence of long outliers
        # and allow two character widths for wide glyphs.
        lengths = [2] * len(first)
        for row in chain([first], records):
            for index, value in enumerate(row[:len(first)]):
                for line in value.splitlines():
                    length = sum(2 if east_asian_width(c) in ('W', 'F') else 1 for c in line[:32])
                    lengths[index] = max(lengths[index], min(length, 32))

        # Approximate 10 pt text plus the cell's left and right padding.
        return cls([12 + 6 * length for length in lengths], has_header)
