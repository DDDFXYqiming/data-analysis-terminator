"""Read-only presentation values for optional report-table data bars."""
from __future__ import annotations

import math
import re
from decimal import Decimal
from typing import Any

_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[+-]?[0-9]+)?", re.I)


def bar_number(raw: Any) -> float | None:
    if isinstance(raw, str):
        raw = raw.strip()
        if not _NUMBER.fullmatch(raw):
            return None
    elif isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal)):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def bar_range(config: Any, values: list[Any]) -> tuple[float, float] | None:
    if not isinstance(config, dict):
        return None
    if config.get("mode") == "fixed":
        raw_low, raw_high = config.get("min"), config.get("max")
        if any(isinstance(n, (bool, str)) for n in (raw_low, raw_high)):
            return None
        low, high = bar_number(raw_low), bar_number(raw_high)
        if low is not None and high is not None and low <= 0 <= high and low < high:
            return low, high
        return None
    if config.get("mode") != "auto":
        return None
    low = high = 0.0
    for raw in values:
        value = bar_number(raw)
        if value is not None:
            low, high = min(low, value), max(high, value)
    return low, high


def bar_cell(raw: Any, bounds: tuple[float, float] | None) -> tuple[list[float | bool], str] | None:
    value = bar_number(raw)
    if bounds is None or value is None:
        return None
    low, high = bounds
    scale = max(-low, high) or 1
    span = high / scale - low / scale or 1

    def position(number: float) -> float:
        return 100 * (number / scale - low / scale) / span

    zero = position(0)
    end = position(max(low, min(high, value)))
    positions = [round(zero, 7), round(min(zero, end), 7), round(abs(end - zero), 7), value < 0]
    overflow = "低于下界" if value < low else "高于上界" if value > high else ""
    return positions, overflow
