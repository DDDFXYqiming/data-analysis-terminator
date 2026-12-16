"""Presentation-only, ordered period values for one row of a report table."""
from __future__ import annotations

from typing import Any

from terminator.render.table_data_bars import bar_number
from terminator.render.table_rows import table_cell


def spark_rule(column: dict) -> dict | None:
    if any(column.get(key) is not None for key in ("threshold", "data_bar", "cell_mark")):
        return None
    raw = column.get("sparkline")
    if not isinstance(raw, dict) or raw.get("scale") not in ("row", "column") or ("order" in raw and raw["order"] != "latest_desc"):
        return None
    fields = raw.get("fields")
    if (not isinstance(fields, list) or not 1 <= len(fields) <= 12 or
            not all(isinstance(f, str) and f.strip() for f in fields) or len(set(fields)) != len(fields)):
        return None
    return raw


def spark_values(row: dict, rule: dict) -> list[float | None]:
    return [bar_number(table_cell(row, key)) for key in rule["fields"]]


def spark_ends(values: list[float | None]) -> tuple[int, int] | None:
    present = [i for i, v in enumerate(values) if v is not None]
    return (present[0], present[-1]) if present else None


def spark_extent(series: list[list[float | None]]) -> tuple[float, float] | None:
    low, high = float("inf"), float("-inf")
    for values in series:
        for n in values:
            if n is not None:
                low, high = min(low, n), max(high, n)
    return None if low == float("inf") else (low, high)


def spark_points(values: list[float | None], extent: tuple[float, float] | None) -> list[list[float] | None]:
    if extent is None:
        return []
    low, high = extent
    scale = max(abs(low), abs(high)) or 1
    span = high / scale - low / scale
    return [
        None if n is None else [
            round(50 if len(values) == 1 else 4 + 92 * i / (len(values) - 1), 5),
            round(12 if span == 0 else 20 - 16 * (n / scale - low / scale) / span, 5),
        ]
        for i, n in enumerate(values)
    ]


def sort_sparks(rows: list[dict], rule: dict | None) -> list[dict]:
    if not rule:
        return rows

    def key(row: dict) -> tuple[bool, float]:
        values = spark_values(row, rule)
        ends = spark_ends(values)
        latest = values[ends[1]] if ends else None
        return latest is None, -latest if latest is not None else 0

    return sorted(rows, key=key)
