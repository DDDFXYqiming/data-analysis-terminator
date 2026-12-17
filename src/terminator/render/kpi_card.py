"""Period-backed KPI display shared by the text and image outputs."""
from __future__ import annotations

from datetime import date, timedelta
from math import isfinite
import re


def _key(text):
    return (re.sub(r"[0-9]+", lambda m: m[0].zfill(20), text), text)


def _name(value):
    if isinstance(value, str):
        return value.strip()
    if type(value) in (int, float) and isfinite(value):
        return str(int(value)) if value == int(value) else str(value)
    return ""


def _number(value):
    if type(value) in (int, float, str) and re.fullmatch(
        r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", str(value).strip()
    ):
        n = float(value)
        return n if isfinite(n) else None
    return None


def _calendar(periods, current, count):
    size = len(current)
    if size not in (7, 10):
        return []

    def parse(s):
        return date.fromisoformat(s + "-01" if size == 7 else s)

    try:
        point = parse(current)
        if not all(len(s) == size and parse(s).isoformat()[:size] == s for s in periods):
            return []
    except ValueError:
        return []
    result = []
    for _ in range(count):
        key = point.isoformat()[:size]
        if key < periods[0]:
            break
        result.insert(0, key)
        if point == date.min:
            break
        point -= timedelta(days=1)
        if size == 7:
            point = point.replace(day=1)
    return result


def evaluate(rows, cfg):
    from terminator.render.table_rows import table_cell as cell

    period, value = _name(cfg.get("period")), _name(cfg.get("value"))
    group, scope = _name(cfg.get("group_field")), _name(cfg.get("group_value"))
    if not period or not value:
        return {"problem": "先选择周期字段和数值字段"}
    if group and not scope:
        return {"problem": "请选择一个分组，当前值和趋势将取同组数据"}
    values = {}
    for row in rows if isinstance(rows, (list, tuple)) else ():
        if not isinstance(row, dict) or (group and _name(cell(row, group)) != scope):
            continue
        time = _name(cell(row, period))
        if not time:
            continue
        if time in values:
            return {"problem": "同一周期有多行，请选单个分组或绑定已按周期汇总的指标"}
        values[time] = _number(cell(row, value))
    periods = sorted(values, key=_key)
    if not periods:
        return {"problem": "这组数据没有可用周期"}
    current = _name(cfg.get("current")) or periods[-1]
    past = [s for s in periods if _key(s) < _key(current)]
    calendar = _calendar(periods, current, 2)
    baseline = _name(cfg.get("baseline")) or (calendar[-2] if len(calendar) > 1 else past[-1] if past else "")
    now, before = values.get(current), values.get(baseline)
    delta = _number(now - before) if now is not None and before is not None else None
    rate = _number(delta / abs(before) * 100) if delta is not None and before else None
    direction = cfg.get("direction")
    verdict = "" if delta is None else "持平" if delta == 0 else (
        "改善" if (delta > 0) == (direction == "higher") else "变差"
    ) if direction in ("higher", "lower") else "不评价"
    try:
        count = max(2, min(12, int(cfg.get("points") or 5)))
    except (TypeError, ValueError, OverflowError):
        count = 5
    window = _calendar(periods, current, count) or [*past, current][-count:]
    points = [(p, values.get(p)) for p in window] if cfg.get("trend") is True else []
    return dict(problem="", points=points, current=current, baseline=baseline, now=now, before=before,
                delta=delta, rate=rate, verdict=verdict, unit=_name(cfg.get("unit")))


def format_value(number):
    if number is None:
        return "缺失"
    return f"{number:,.2f}".rstrip("0").rstrip(".")


def describe(card, *, stacked=False):
    from html import escape
    from terminator.render.table_section import _escape_table

    def clean(s):
        return _escape_table(escape(" ".join(str(s).split())))

    def with_unit(n):
        return clean(format_value(n)) + (clean(card["unit"]) if n is not None else "")

    def signed(n, suffix):
        return ("+" if n > 0 else "") + format_value(n) + suffix

    now = f"本期（{clean(card['current'])}）：**{with_unit(card['now'])}**"
    prior = f"对比（{clean(card['baseline']) or '无基期'}）：{with_unit(card['before'])}"
    details = [prior]
    if card["delta"] is not None:
        delta = card["delta"]
        move = "上升" if delta > 0 else "下降" if delta < 0 else "持平"
        details.append(f"{move} {signed(delta, clean(card['unit']))}")
    rate = signed(card["rate"], "%") if card["rate"] is not None else "不可算"
    details.append(f"变化率 {rate}")
    if card["verdict"]:
        details.append(card["verdict"])
    if stacked:
        return [now, "", *[line for part in details for line in (part, "")]]
    return [now, "", "；".join(details), ""]
