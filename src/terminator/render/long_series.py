"""Align long-form charts before sorting or limiting; see web/src/longSeries.ts."""
from __future__ import annotations

import re
from math import isfinite


def _name(cell):
    if isinstance(cell, str):
        return cell.strip()
    if type(cell) in (int, float) and isfinite(cell):
        return str(int(cell)) if cell == int(cell) else str(cell)
    return ""


def _natural(s):
    return re.sub(r"[0-9]+", lambda m: m[0].zfill(20), s), s


def align(rows, label, field, value, line, limit=0, order=None, sort_series=None):
    from terminator.render.table_section import _value

    buckets: dict[str, dict[str, float]] = {}
    groups = set()
    for row in rows:
        if not isinstance(row, dict):
            continue

        def cell(key):
            return row[key] if key in row else _value(row, key)

        x, group = _name(cell(label)), _name(cell(field))
        if not x or not group:
            continue
        groups.add(group)
        bucket = buckets.setdefault(x, {})
        raw = cell(value)
        if isinstance(raw, bool) or not re.fullmatch(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", str(raw).strip()):
            continue
        n = float(raw)
        if isfinite(n):
            bucket[group] = bucket.get(group, 0.0) + n

    labels = list(buckets)
    if line:
        labels.sort(key=_natural)
        if limit > 0:
            labels = labels[-limit:]
    else:
        if order in ("asc", "desc"):
            def rank(x):
                b = buckets[x]
                score = b.get(sort_series) if sort_series else sum(b.values()) if b else None
                return score is None, (score or 0) * (-1 if order == "desc" else 1)
            labels.sort(key=rank)
        if limit > 0:
            labels = labels[:limit]
    if len(groups) > 12:
        return [], {}, "系列超过 12 个，请缩小范围或更换系列字段"
    if len(labels) > 100:
        return [], {}, "类别超过 100 个，请设置展示上限"
    if not line and order and sort_series and sort_series not in groups:
        return [], {}, "排序系列已不存在，请重新选择"
    if not labels:
        return [], {}, "请检查标签和系列字段，当前没有可用分组"
    return labels, {g: [buckets[x].get(g) for x in labels] for g in sorted(groups, key=_natural)}, ""


def readable(labels, series, title):
    # Plain Markdown fallback: no internal chart placeholder, no raw HTML from data.
    from html import escape

    def clean(s):
        return escape(" ".join(str(s).split())).replace("|", "｜").replace("[", "［").replace("]", "］")

    lines = [clean(title) + "（同类同系列求和，缺失不计为零）", ""]
    for i, label in enumerate(labels):
        parts = [f"{clean(key)}：{values[i] if values[i] is not None else '缺失'}" for key, values in series.items()]
        lines.append(f"- {clean(label)} · " + "；".join(parts))
    return [*lines, ""]
