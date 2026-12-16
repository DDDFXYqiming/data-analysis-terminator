"""Opt-in table cell markers. Only classify supplied raw values, never change a metric."""
from __future__ import annotations

from typing import Any

from terminator.render.table_data_bars import bar_number

TONES = frozenset(("bad", "neutral", "good"))


def _number(value: Any) -> float | None:
    return bar_number(value) if type(value) in (int, float) else None


def mark_rule(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    if raw.get("mode") == "direction":
        t = _number(raw.get("tolerance"))
        if t is not None and t >= 0 and raw.get("good") in ("up", "down", "none"):
            return raw
        return None
    if raw.get("mode") != "ranges":
        return None
    cuts, levels = raw.get("cuts"), raw.get("levels")
    if not isinstance(cuts, list) or not 1 <= len(cuts) <= 5 or not isinstance(levels, list) or len(levels) != len(cuts) + 1:
        return None
    last = float("-inf")
    for cut in cuts:
        if not isinstance(cut, dict) or cut.get("equal") not in ("lower", "upper"):
            return None
        n = _number(cut.get("at"))
        if n is None or n <= last:
            return None
        last = n
    for level in levels:
        if not isinstance(level, dict) or not isinstance(level.get("label"), str) or len(level["label"]) > 24:
            return None
        if not isinstance(level.get("tone"), str) or level["tone"] not in TONES:
            return None
    return raw


def _level_text(level: dict, i: int) -> str:
    return " ".join(level["label"].split()) or f"第 {i + 1} 档"


def mark_legend(rule: dict) -> str:
    if rule["mode"] == "direction":
        direction = {"up": "上升为改善", "down": "下降为改善", "none": "只标方向"}[rule["good"]]
        return f"{direction}；持平容差 ±{rule['tolerance']}（按原值单位）"
    parts = []
    cuts = rule["cuts"]
    for i, level in enumerate(rule["levels"]):
        lo = cuts[i - 1] if i else None
        hi = cuts[i] if i < len(cuts) else None
        left = ("[" if lo["equal"] == "upper" else "(") + str(lo["at"]) if lo else "(−∞"
        right = (str(hi["at"]) + ("]" if hi["equal"] == "lower" else ")")) if hi else "+∞)"
        parts.append(f"{left}, {right} {_level_text(level, i)}")
    return "；".join(parts) + "（按原数值）"


def cell_mark(raw: Any, rule: dict | None) -> tuple[str, str, bool] | None:
    if rule is None:
        return None
    n = bar_number(raw)
    if rule["mode"] == "ranges":
        if n is None:
            return None
        i = next((i for i, c in enumerate(rule["cuts"]) if n < c["at"] or
                  (n == c["at"] and c["equal"] == "lower")), len(rule["cuts"]))
        level = rule["levels"][i]
        return _level_text(level, i), level["tone"], False
    if n is None:
        return "无可比值", "neutral", False
    if n == 0:
        return "→ 零变化", "neutral", False
    if abs(n) <= rule["tolerance"]:
        return "→ 持平", "neutral", n > 0
    up = n > 0
    arrow = "↑" if up else "↓"
    if rule["good"] == "none":
        return arrow + (" 上升" if up else " 下降"), "neutral", up
    good = up == (rule["good"] == "up")
    return arrow + (" 改善" if good else " 不利"), "good" if good else "bad", up
