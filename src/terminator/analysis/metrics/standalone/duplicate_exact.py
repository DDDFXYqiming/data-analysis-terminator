"""Exact equality for streamed duplicate scans, with bounded raw-key memory."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import groupby
from operator import itemgetter
import re
import sqlite3
from typing import Any

from terminator.analysis.metrics.standalone.same_record_signals import literal_signals


ATTRIBUTION = "duplicate_theme_attribution"


def scalar(value: Any) -> str:
    return "" if value is None else str(value)


def calendar_month(value: Any) -> str:
    text = scalar(value).strip()
    match = re.fullmatch(r"(\d{4})-?(0[1-9]|1[0-2])", text)
    if match:
        return f"{match[1]}-{match[2]}" if int(match[1]) else ""
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return value.date().isoformat()[:7]


def timestamp(value: Any) -> str:
    try:
        dt = datetime.fromisoformat(scalar(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    # Do not presume a time zone for a value that doesn't specify one.
    return (dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt).isoformat()


@dataclass(frozen=True)
class ExactPolicy:
    key: str
    window: str
    blanks: str
    minimum: int
    min_chars: int
    attribution: bool = False

    @property
    def raw(self) -> bool:
        return self.key == "province_grid_raw"

    @classmethod
    def parse(cls, params):
        key = params.get("duplicate_key", "legacy_grid_normalized")
        window = params.get("duplicate_window", "combined")
        blanks = params.get("duplicate_blank_keys", "exclude" if key == "province_grid_raw" else "group")
        minimum = params.get("duplicate_min_repeats", 2)
        # Preserve the historical conversion and default for old saved profiles.
        min_chars = int(params.get("min_chars", 1 if key == "province_grid_raw" else 4))
        if key not in ("legacy_grid_normalized", "province_grid_raw"):
            raise ValueError("请选择旧版归一化或省份＋网格＋原始正文")
        if window not in ("combined", "per_month"):
            raise ValueError("重复统计窗口只能是全期合并或逐月分组")
        if blanks not in ("exclude", "group"):
            raise ValueError("空省份或网格请选择排除或作为独立组")
        if type(minimum) is not int or not 2 <= minimum <= 100000:
            raise ValueError("最少重复行数必须为 2–100000")
        if key == "province_grid_raw" and min_chars < 1:
            raise ValueError("原文分组的最短正文至少为 1 个字符")
        if params.get("duplicate_month_field") is not None and (
            not isinstance(params["duplicate_month_field"], str) or not params["duplicate_month_field"].strip()
        ):
            raise ValueError("请选择可用于归月的字段")
        attribution = params.get(ATTRIBUTION, False)
        if type(attribution) is not bool or (attribution and (key != "province_grid_raw"
                or params.get("scope", "default") != "default"
                or params.get("meaning_prompt") or params.get("reason_prompt"))):
            raise ValueError("逐记录主题归因须按当前授权范围比较原文，不接受模型提示或范围外取数")
        return cls(key, window, blanks, minimum, max(min_chars, 1), attribution)

    def bind(self, raw, normalized, province, grid, month):
        text = raw if self.raw else normalized
        if not text.strip() or not self.raw and not text.strip("*＊"):
            return "blank_content", None
        if len(text) < self.min_chars:
            return "short_content", None
        if self.blanks == "exclude" and self.raw and not province.strip():
            return "blank_province", None
        if self.blanks == "exclude" and not grid.strip():
            return "blank_grid", None
        if self.window == "per_month" and not month:
            return "unknown_month", None
        key_province = province if self.raw and province.strip() else ""
        key_grid = grid if not self.raw or grid.strip() else ""
        return "", (key_province, month, key_grid, text)


@dataclass
class ExactGroup:
    count: int
    sample: str
    provinces: Counter[str]
    days: set[str]
    orders: set[str]
    times: set[str]
    theme: str
    business_object: str
    fallback_object: bool
    grid: str
    month: str
    promoted_at: int
    attribution: Counter[tuple[str, bool]] | None = None
    periods: set[str] | None = None
    month_counts: Counter[str] | None = None
    signals: tuple[bool | None, bool | None] = (None, None)


class ExactRows:
    def __init__(self):
        # SQLite owns the anonymous temporary file and deletes it when closed.
        # The key holds the actual text under BINARY equality, never a digest.
        self.db = sqlite3.connect("")
        self.db.execute("PRAGMA cache_size=-8192")
        self.db.execute("PRAGMA journal_mode=OFF")  # Disposable private scratch database.
        self.db.execute("""
            CREATE TABLE scan (
                province_key TEXT, month TEXT, grid TEXT, content TEXT, seq INTEGER,
                province TEXT, day TEXT, order_id TEXT, created TEXT, theme TEXT, object TEXT, fallback_object INTEGER,
                actual_period TEXT,
                PRIMARY KEY (province_key, month, grid, content, seq)
            ) WITHOUT ROWID
        """)

    def add_page(self, rows):
        self.db.executemany("INSERT INTO scan VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)

    def finish(self, minimum: int, attribution=False, joint=None) -> list[ExactGroup]:
        out = []
        try:
            cursor = self.db.execute("SELECT * FROM scan ORDER BY province_key, month, grid, content, seq")
            for (_, month, grid, sample), group in groupby(cursor, itemgetter(0, 1, 2, 3)):
                first = next(group)
                second = next(group, None)
                if second is None:
                    continue
                provinces = Counter((first[5], second[5]))
                days, orders, times = ({first[i], second[i]} for i in (6, 7, 8))
                count, promoted = 2, second[4]
                themes = Counter((row[9], bool(row[11])) for row in (first, second)) if attribution else None
                periods = {first[12], second[12]} if attribution else None
                month_counts = Counter((first[12],second[12])) if joint is not None else None
                for row in group:
                    count += 1
                    if count == minimum:
                        promoted = row[4]
                    provinces[row[5]] += 1
                    days.add(row[6])
                    orders.add(row[7])
                    times.add(row[8])
                    if themes is not None:
                        themes[row[9], bool(row[11])] += 1
                        periods.add(row[12])
                    if month_counts is not None:
                        month_counts[row[12]] += 1
                if count >= minimum:
                    chosen = second[9]
                    if themes is not None:
                        totals = Counter()
                        for (theme, _), n in themes.items():
                            totals[theme] += n
                        chosen = min(totals, key=lambda key: (-totals[key], key))
                    out.append(ExactGroup(count, sample[:160], provinces, days, orders, times, chosen,
                                          second[10], bool(second[11]), grid, month, promoted, themes, periods,
                                          month_counts, literal_signals(sample, *joint) if joint is not None else (None,None)))
        finally:
            self.close()
        return out if attribution else sorted(out, key=lambda item: item.promoted_at)

    def close(self):
        self.db.close()
