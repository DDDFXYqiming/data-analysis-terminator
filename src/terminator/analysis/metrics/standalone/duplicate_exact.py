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
DIAGNOSTICS = "duplicate_exact_diagnostics"
DIAG_SUMMARY = "exact_diagnostic_summary"
DIAG_GROUPS = "exact_diagnostic_groups"
DIAG_LAYERS = "exact_diagnostic_layers"
EXCLUSIONS = "exact_exclusion_rows"
DIAG_COUNTS = ("all_rows", "eligible_rows", "excluded_rows", "groups", "involved_rows", "leave_one_excess")
_DIAG_FIELDS = ("province_field", "grid_field", "content_field", "record_field", "duplicate_month_field")
_DIAG_MAX_ROWS = 250_000
_DIAG_MAX_BYTES = 64 * 1024**2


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

    def finish(self, minimum: int, attribution=False, joint=None, *, diagnostics=False,
               release=True) -> list[ExactGroup]:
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
                month_counts = Counter((first[12],second[12])) if joint is not None or diagnostics else None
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
            if release:
                self.close()
        return out if attribution or diagnostics else sorted(out, key=lambda item: item.promoted_at)

    def close(self):
        self.db.close()


def diagnostic_fields(params, data=None):
    """Recognize only the explicit, exact-only public diagnostic path."""
    enabled = params.get(DIAGNOSTICS, False)
    if type(enabled) is not bool:
        raise ValueError("精确诊断开关须为布尔值")
    if not enabled:
        return None
    from terminator.analysis.metrics.standalone import duplicate_intake, similar_review

    if (params.get("scope", "default") != "default"
            or params.get("inputs") or params.get("meaning_prompt") or params.get("reason_prompt")
            or params.get(ATTRIBUTION) is True or duplicate_intake.enabled(params) or similar_review.enabled(params)
            or params.get(similar_review.BUDGETED) is True):
        raise ValueError("精确诊断只读当前授权范围单独运行，不能同时开启其它核对或模型处理")
    fields = tuple(params.get(key) for key in _DIAG_FIELDS)
    if (any(not isinstance(field, str) or not field.strip() or field != field.strip()
            or len(field) > 200 or not field.isprintable() or any(x in field for x in "*?[]")
            for field in fields) or len(set(fields)) != len(fields)):
        raise ValueError("精确诊断须明确选择不同的分组、子键、正文、业务号和账期字段")
    if data is not None:
        types = data.get("field_types") or {}
        text = {"text", "keyword", "string"}
        if (types.get(fields[2]) not in text
                or any(types.get(name) not in text | {"integer"} for name in (fields[0], fields[1], fields[3]))
                or types.get(fields[4]) not in text | {"integer", "date", "datetime"}):
            raise ValueError("精确诊断必须使用当前方案已声明的文本正文及可分组的键和账期")
    top = params.get("top_size", 30)
    if type(top) is not int or not 1 <= top <= 10000:
        raise ValueError("精确诊断的展示组数须为 1–10000")
    return fields


def diagnostic_collector(definition, fields):
    """Use the same on-disk equality key; publish only an anonymous count view."""
    from terminator.analysis.metrics.standalone._record_scan import RecordCollector

    policy = ExactPolicy.parse(definition.params)
    top = definition.params.get("top_size", 30)
    exact = ExactRows()
    seen = Counter()
    eligible = Counter()
    excluded = Counter()
    total = byte_count = 0
    as_text = scalar if policy.raw else lambda value: str(value or "")

    def consume(page):
        nonlocal total, byte_count
        batch = []
        for hit in page:
            src = hit.get("_source") or {}
            region, grid, raw, order = (as_text(src.get(key)) for key in fields[:4])
            if not region.strip():
                region = ""
            if not order.strip():
                order = ""
            month = calendar_month(src.get(fields[4]))
            total += 1
            byte_count += sum(len(item.encode("utf-8")) for item in (region, grid, raw, order))
            if total > _DIAG_MAX_ROWS or byte_count > _DIAG_MAX_BYTES:
                raise ValueError("精确诊断超出完整读取预算；请缩小范围，未返回部分结果")
            layers = (("month", month), ("region", region))
            seen.update(layers)
            reason, key = policy.bind(raw, "".join(raw.split()), region, grid,
                                      month if policy.window == "per_month" else "")
            if key is None:
                excluded[reason] += 1
                continue
            eligible.update(layers)
            batch.append((*key, total, region, "", order, "", "", "", False, month))
        exact.add_page(batch)

    def finish():
        groups = exact.finish(policy.minimum, diagnostics=True)
        involvement = Counter()
        group_hits = Counter()
        excess = Counter()
        evidence = []
        for i, group in enumerate(groups, 1):
            evidence.append({
                "group_id": f"G{i:06d}", "month": group.month or None,
                "involved_rows": group.count, "leave_one_excess": group.count - 1,
                "distinct_orders": len(group.orders - {""}),
                "region_count": len(group.provinces.keys() - {""}),
                "distinct_months": len(group.month_counts.keys() - {""}),
            })
            for axis, partition in (("month", group.month_counts), ("region", group.provinces)):
                for key, count in partition.items():
                    slot = axis, key
                    involvement[slot] += count
                    group_hits[slot] += 1
                    excess[slot] += count - 1

        regions = {name: f"R{i:06d}" for i, name in enumerate(sorted(k for axis, k in seen if axis == "region" and k), 1)}
        layers = [{"axis": axis, "bucket": (scope if axis == "month" else regions.get(scope)) or None,
                   "all_rows": seen[axis, scope], "eligible_rows": eligible[axis, scope],
                   "excluded_rows": seen[axis, scope] - eligible[axis, scope],
                   "groups": group_hits[axis, scope], "involved_rows": involvement[axis, scope],
                   "leave_one_excess": excess[axis, scope]}
                  for axis, scope in sorted(seen)]
        evidence.sort(key=lambda row: (-row["involved_rows"], row["group_id"]))
        omitted = max(0, len(evidence) - top)
        out = sum(excluded.values())
        totals = {"all_rows": total, "eligible_rows": total - out, "excluded_rows": out,
                  "groups": len(groups), "involved_rows": sum(g.count for g in groups),
                  "leave_one_excess": sum(g.count - 1 for g in groups)}
        return {
            "id": definition.id, DIAGNOSTICS: True, "exact_totals": totals,
            DIAG_SUMMARY: [{**totals, "displayed_groups": min(len(groups), top), "omitted_groups": omitted,
                            "key_mode": policy.key, "window": policy.window, "blank_policy": policy.blanks,
                            "minimum_repeats": policy.minimum, "min_chars": policy.min_chars, "display_limit": top}],
            EXCLUSIONS: [{"reason": code, "count": n} for code, n in sorted(excluded.items())],
            DIAG_GROUPS: evidence[:top], DIAG_LAYERS: layers,
            "rowset_coverage": {DIAG_SUMMARY: "complete", EXCLUSIONS: "complete", DIAG_LAYERS: "complete",
                                DIAG_GROUPS: "limited" if omitted else "complete"},
        }

    return RecordCollector(consume, finish, exact.close)


class ExactMemberRange:
    """Private grouped row multiplicities for consumers inside one authorized scan."""

    def __init__(self, profile=None, *, disk_limit=128*1024**2):
        from pathlib import Path
        from shutil import disk_usage
        from tempfile import TemporaryDirectory

        self.scratch = self.db = self.pending = None
        try:
            root = None
            if profile is not None:
                from terminator.data.revisions import storage

                root = (storage(Path(profile)) / "member-scratch").absolute()
                if root.resolve() != root:
                    raise ValueError("精确成员临时目录不能重定向")
                root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.scratch = TemporaryDirectory(prefix="terminator-members-", dir=root)
            folder = Path(self.scratch.name)
            usable = min(disk_limit, disk_usage(folder).free - 64 * 1024**2)
            self.db = sqlite3.connect(folder / "members.sqlite")
            page = self.db.execute("PRAGMA page_size").fetchone()[0]
            if usable < 10 * page:
                raise ValueError("精确成员临时盘不足，未生成部分汇总")
            self.disk_limit = usable // page * page
            self.db.execute(f"PRAGMA max_page_count={usable // page}")
            self.db.executescript("""
                PRAGMA cache_size=-4096;
                PRAGMA journal_mode=OFF;
                PRAGMA synchronous=OFF;
                PRAGMA temp_store=FILE;
                CREATE TABLE matched_key (
                    id INTEGER PRIMARY KEY, site TEXT, period TEXT, device TEXT, body TEXT, amount INTEGER NOT NULL,
                    UNIQUE (site, period, device, body)
                );
                CREATE TABLE member (
                    group_id INTEGER, bucket TEXT, amount INTEGER NOT NULL,
                    PRIMARY KEY (group_id, bucket)
                ) WITHOUT ROWID;
            """)
        except (OSError, sqlite3.Error) as exc:
            self.close()
            raise ValueError("精确成员临时存储不可用，未生成部分汇总") from exc
        except BaseException:
            self.close()
            raise

    def add(self, key, bucket):
        if self.pending is not None and self.pending[:2] == (key, bucket):
            self.pending = (key, bucket, self.pending[2]+1)
            return
        self._flush()
        self.pending = (key, bucket, 1)

    def _flush(self):
        if self.pending is None:
            return
        key, bucket, amount = self.pending
        try:
            self.db.execute("""
                INSERT INTO matched_key (site,period,device,body,amount) VALUES (?,?,?,?,?)
                ON CONFLICT (site,period,device,body) DO UPDATE SET amount=amount+excluded.amount
            """, (*key, amount))
            group = self.db.execute("""
                SELECT id FROM matched_key WHERE site=? AND period=? AND device=? AND body=?
            """, key).fetchone()[0]
            self.db.execute("""
                INSERT INTO member VALUES (?,?,?)
                ON CONFLICT (group_id,bucket) DO UPDATE SET amount=amount+excluded.amount
            """, (group, bucket, amount))
        except sqlite3.Error as exc:
            raise ValueError(f"精确成员临时盘额度 {self.disk_limit:,} 字节不足或存储不可用；"
                             "请核对可用磁盘与 DAT_TOPIC_MEMBER_MAX_SPOOL_MIB，未生成部分汇总") from exc
        self.pending = None

    def members(self, minimum):
        """Yield only qualifying bucket multiplicities; never emit a source record ID."""
        self._flush()
        try:
            yield from self.db.execute("""
                SELECT k.body,m.bucket,m.amount FROM member m
                JOIN matched_key k ON m.group_id=k.id WHERE k.amount>=?
            """, (minimum,))
        except sqlite3.Error as exc:
            raise ValueError("精确成员组无法完整归并，未生成部分汇总") from exc

    def usage(self):
        self._flush()
        return {"spool_bytes": self.db.execute("PRAGMA page_size").fetchone()[0]
                               * self.db.execute("PRAGMA page_count").fetchone()[0],
                "spool_limit_bytes": self.disk_limit}

    def close(self):
        self.pending = None
        try:
            if self.db is not None:
                self.db.close()
                self.db = None
        finally:
            if self.scratch is not None:
                self.scratch.cleanup()
                self.scratch = None
