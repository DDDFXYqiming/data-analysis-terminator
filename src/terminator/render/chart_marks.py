"""Style and hand-selected marks for one plotted series; never infer an anomaly."""
from __future__ import annotations

import json
import re
from math import isfinite
from urllib.parse import quote, unquote

_TYPES = {"bar", "barh", "line"}
_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[+-]?[0-9]+)?", re.I)


def _text(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def points(rows, label_key, value_key, limit, order):
    """The same finite category totals used by the ordinary chart preview."""
    from terminator.render.table_section import _value

    if isinstance(rows, dict):
        rows = [{"key": key, "count": value} for key, value in rows.items()]
    if not isinstance(rows, (list, tuple)):
        return {}
    rows = [row for row in rows if isinstance(row, dict)]
    ordered = order in ("asc", "desc")
    totals = {}
    for row in rows[:limit or None] if not ordered else rows:
        label = row[label_key] if label_key in row else _value(row, label_key)
        value = row[value_key] if value_key in row else _value(row, value_key)
        if type(label) not in (str, int, float) or not str(label).strip():
            continue
        if isinstance(value, str) and not _NUMBER.fullmatch(value.strip()):
            continue
        if type(value) not in (int, float, str):
            continue
        try:
            n = float(value)
        except (ValueError, OverflowError):
            continue
        if not isfinite(n):
            continue
        key = str(int(label)) if isinstance(label, float) and isfinite(label) and label.is_integer() else str(label)
        totals[key] = totals.get(key, 0.0) + n
    if ordered:
        totals = dict(sorted(totals.items(), key=lambda item: item[1], reverse=order == "desc")[:limit or None])
    return totals


def decoration(block, options, data, rows_key: str, label_key: str, value_key: str, chart_type: str, limit: int):
    if chart_type not in _TYPES or block.get("group") or options.get("series_field") or options.get("numerator") or "," in value_key:
        return {}, []
    raw_axes = block.get("chart_axes")
    raw_axes = raw_axes if isinstance(raw_axes, dict) else {}
    axes = {axis: value for axis, length in (("category", 36), ("value", 36), ("unit", 12))
            if (value := _text(raw_axes.get(axis), length))}
    annotation = block.get("chart_annotation")
    marks = []
    if isinstance(annotation, dict) and annotation.get("binding") == [str(block.get("metric") or ""), rows_key, label_key, value_key]:
        saved = annotation.get("points")
        if isinstance(saved, list):
            from terminator.render.table_section import _value

            rows = data[rows_key] if rows_key in data else _value(data, rows_key)
            placed = points(rows, label_key, value_key, limit, options.get("value_order"))
            selected = {}
            for row in saved:
                if not isinstance(row, dict):
                    continue
                label = row.get("label")
                if not isinstance(label, str) or not label.strip() or len(label) > 180 or label in selected:
                    continue
                selected[label] = _text(row.get("note"), 48)
                if len(selected) == 3:
                    break
            marks = [(label, number, note) for number, (label, note) in enumerate(selected.items(), 1)
                     if label in placed and isfinite(placed[label])]
    packed = {"axes": axes, "anchors": [(label, number) for label, number, _note in marks]}
    return (packed if axes or marks else {}), marks


def encode(value):
    return quote(json.dumps(value, ensure_ascii=False, separators=(",", ":")), safe="")


def decode(encoded):
    if not encoded or len(encoded) > 12000:
        return {}, []
    try:
        value = json.loads(unquote(encoded))
    except (ValueError, TypeError):
        return {}, []
    if not isinstance(value, dict):
        return {}, []
    axes = value.get("axes")
    axes = {k: _text(axes.get(k), length) for k, length in (("category", 36), ("value", 36), ("unit", 12))} if isinstance(axes, dict) else {}
    notes = value.get("anchors")
    if not isinstance(notes, list):
        return axes, []
    return axes, [(label, n) for row in notes[:3] if isinstance(row, list) and len(row) == 2
                  for label, n in [row] if isinstance(label, str) and 0 < len(label) <= 180
                  and type(n) is int and 1 <= n <= 3]
