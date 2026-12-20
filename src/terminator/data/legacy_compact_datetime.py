"""Strict compact clocks shared by old workbook derivation and duration review."""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from math import isfinite

_COMPACT = re.compile(r"([0-9]{14})(?:\.0+)?\Z")


def compact_clock(value: object) -> datetime | None:
    if isinstance(value, str):
        text = value.strip()
    elif type(value) is int:
        if not 10**13 <= value < 10**14:
            return None
        text = str(value)
    elif type(value) is float:
        if not isfinite(value) or not 10**13 <= value < 10**14 or not value.is_integer():
            return None
        text = str(int(value))
    elif isinstance(value, Decimal):
        if not value.is_finite() or not 10**13 <= value < 10**14 or value != value.to_integral_value():
            return None
        text = str(int(value))
    else:
        return None
    match = _COMPACT.fullmatch(text)
    if not match:
        return None
    digits = match[1]
    try:
        return datetime.fromisoformat(f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
                                      f"T{digits[8:10]}:{digits[10:12]}:{digits[12:14]}")
    except ValueError:
        return None
