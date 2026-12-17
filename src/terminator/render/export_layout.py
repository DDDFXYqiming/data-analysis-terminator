"""Readable size hints for report output, not persisted as editor layout."""
from __future__ import annotations

import math
import re
from collections.abc import Iterator, Sequence

from terminator.render.blocks import Block, ChartPlaceholder, Figure, Paragraph, Table

PX_PER_CM = 96 / 2.54
SMALL_BLOCK_PX = 140
TEXT_BLOCK_PX = 200
CHART_PX = 320
CELL_UNIT_CM = 0.19
CELL_PADDING_CM = 0.36

_NUMBER_SUFFIXES = ("%", "％", "元", "万元", "万", "人", "次", "笔", "单", "小时", "分钟", "天")
_DATE = re.compile(r"^\d{4}[-/.年]\d{1,2}([-/\.月]\d{1,2}日?)?$")


def _display_len(value: object) -> int:
    # Same wide-character weighting previously used for Word column sizing.
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in str(value))


def _number_like(value: str) -> bool:
    text = value.strip().replace(",", "").replace("，", "")
    if not text:
        return False
    for suffix in _NUMBER_SUFFIXES:
        if text.endswith(suffix):
            text = text[:-len(suffix)].strip()
            break
    return text.lstrip("+-−").replace(".", "", 1).isdigit() and text.count(".") <= 1


def _column_kind(head_len: int, values: list[str], widest: int) -> str:
    if values:
        if sum(map(_number_like, values)) / len(values) >= 0.6:
            return "numeric"
        if sum(1 for v in values if _DATE.fullmatch(v.strip())) / len(values) >= 0.6:
            return "date"
    return "short" if widest and widest <= 6 and head_len <= 8 else "long"


def table_measures(headers: Sequence, rows: Sequence, locks: Sequence = ()):
    """Return (kind, display widths, lock) once per column for both outputs."""
    for i, header in enumerate(headers):
        values = list(filter(str.strip, (str(row[i]) if i < len(row) else "" for row in rows)))
        lengths = sorted(map(_display_len, values))
        widest = lengths[-1] if lengths else 0
        p90 = lengths[min(len(lengths)-1, int(len(lengths)*.9))] if lengths else 0
        head = _display_len(header)
        raw_lock = locks[i] if i < len(locks) else None
        lock = float(raw_lock) if type(raw_lock) in (int, float) and math.isfinite(raw_lock) and raw_lock > 0 else None
        yield _column_kind(head, values, widest), head, widest, p90, lock


def table_floors_cm(headers: Sequence, rows: Sequence, locks: Sequence = ()):
    """A table's content floor before constraining it to a page or container."""
    for kind, head, widest, _, lock in table_measures(headers, rows, locks):
        if lock is not None:
            yield lock
        elif kind in ("numeric", "date"):
            yield CELL_UNIT_CM * max(widest, 6) + CELL_PADDING_CM
        elif kind == "short":
            yield min(CELL_UNIT_CM * max(widest, head, 2) + CELL_PADDING_CM, 2.2)
        else:
            # Natural Chinese wrap is allowed; don't give a very long heading a whole row by itself.
            yield max(1.5, min(CELL_UNIT_CM * head + CELL_PADDING_CM, 2.8))


def table_floors_px(headers: Sequence, rows: Sequence, locks: Sequence = ()) -> list[int]:
    # CSS cells use 28–32 px inline padding vs 0.36 cm in the document estimate.
    return [min(4096, math.ceil(cm * PX_PER_CM + 18)) for cm in table_floors_cm(headers, rows, locks)]


def readable_px(blocks: Sequence[Block], *, for_html: bool = False) -> float:
    minimum = SMALL_BLOCK_PX
    for block in blocks:
        if isinstance(block, Table):
            if for_html:
                width = sum(table_floors_px(block.headers, block.rows, block.lock_widths))
            else:
                width = sum(table_floors_cm(block.headers, block.rows, block.lock_widths)) * PX_PER_CM
            minimum = max(minimum, width)
        elif isinstance(block, (Figure, ChartPlaceholder)):
            minimum = max(minimum, CHART_PX)
        elif isinstance(block, Paragraph) and _display_len(block.lead + block.text) > 42:
            minimum = max(minimum, TEXT_BLOCK_PX)
    return minimum


def ratios_for(values: Sequence, size: int) -> tuple[float, ...]:
    result = []
    for i in range(size):
        try:
            ratio = float(values[i]) if i < len(values) else 1.0
        except (TypeError, ValueError, OverflowError):
            ratio = 1.0
        result.append(min(100, max(0.1, ratio)) if math.isfinite(ratio) else 1.0)
    return tuple(result)


def fitted_rows(
    minima: Sequence[float], ratios: Sequence[float], available: float,
) -> Iterator[tuple[int, list[float]]]:
    """Pack contiguous cells; divide only the spare room by the user's ratios."""
    start = 0
    while start < len(minima):
        end = start + 1
        used = minima[start]
        while end < len(minima) and used + minima[end] <= available + 1e-6:
            used += minima[end]
            end += 1
        if end == start+1:
            yield start, [available]
        else:
            weights = ratios[start:end]
            spare = max(0, available - used)
            yield start, [minima[i] + spare * weights[i-start] / sum(weights) for i in range(start, end)]
        start = end
