"""Exact monthly intake reconciliation, without disclosing raw IDs or text."""
from __future__ import annotations

from dataclasses import dataclass
import re
import sqlite3

from terminator.analysis.metrics.standalone.duplicate_exact import calendar_month
from terminator.analysis.metrics.standalone.similar_review import enabled as similarity_enabled

MODE = "duplicate_intake_audit"
MONTH = "duplicate_intake_month_field"
INPUTS = (MONTH, "province_field", "record_field", "content_field")
TEXT = {"keyword", "string", "text"}
MAX_ROWS = 1_000_000
MAX_BYTES = 256 * 1024**2
COUNTS = ("observed_rows", "valid_id_rows", "missing_id_rows", "invalid_id_rows", "missing_region_rows",
          "usable_text_rows", "unusable_text_rows")
PERIOD_COUNTS = ("distinct_ids", "month_id_excess", "regional_id_rows", "regional_distinct_ids",
                 "regional_id_excess", "distinct_texts", "month_text_excess")
SUMMARY_COUNTS = ("known_month_rows", "unknown_month_rows", "known_month_id_rows", "known_month_text_rows")
RECEIPT_NOTE = "没有独立实收表回执；不能从工单行、文件名或有记录的地区推断"
PARAMS = {
    MODE: {"type": "boolean", "desc": "按月核对入库行、不同号数和同文余量（只返回计数，不使用模型）"},
    MONTH: {"type": "string", "fieldType": "any", "desc": "入库对账的独立账期字段（年月码或日期）"},
}


def enabled(params):
    return params.get(MODE) is True


@dataclass(frozen=True)
class Rules:
    fields: tuple[str, ...]

    @classmethod
    def parse(cls, params, data):
        active = params.get(MODE, False)
        if type(active) is not bool:
            raise ValueError("按月入库核对开关应为布尔值")
        if not active:
            return None
        if params.get("scope", "default") != "default" or params.get("inputs"):
            raise ValueError("入库核对只读取当前方案授权范围，不绑定其他指标")
        if similarity_enabled(params):
            raise ValueError("入库核对与相似候选请配置为不同指标，两者的余量不可相加")
        fields = tuple(params.get(name) for name in INPUTS)
        if (any(not isinstance(name, str) or not re.fullmatch(r"[^.*?\[\]\s]+(?:\.[^.*?\[\]\s]+)*", name)
                or len(name) > 200 or name.startswith("_") or not name.isprintable() for name in fields)
                or len(set(fields)) != len(INPUTS)):
            raise ValueError("入库核对须显式选择彼此独立的账期、地区、业务号与正文字段")
        types = data.get("field_types") or {}
        if types.get(fields[0]) not in TEXT | {"date", "datetime"} or any(types.get(name) not in TEXT for name in fields[1:]):
            raise ValueError("入库核对只用本方案已声明账期和文本地区、业务号、正文；业务号必须保留文本原值")
        return cls(fields)


def _source(row, name):
    if name in row:
        return row[name]
    for part in name.split("."):
        if not isinstance(row, dict) or part not in row:
            return None
        row = row[part]
    return row


def _text(value):
    return value if isinstance(value, str) and value.strip() else None


def _receipt():
    return {"received_sheets": None, "receipt_status": "missing_source", "receipt_note": RECEIPT_NOTE}


class Audit:
    def __init__(self, rules):
        self.rules = rules
        # Anonymous SQLite scratch holds exact BINARY keys only during this scan,
        # so no hash collision, early grouping limit, or raw values in receipts.
        self.db = sqlite3.connect("")
        self.db.execute("PRAGMA cache_size=-8192")
        self.db.execute("PRAGMA journal_mode=OFF")
        self.db.execute("""CREATE TABLE intake (
            month TEXT NOT NULL, region TEXT, identifier TEXT, body TEXT, invalid_id INTEGER NOT NULL
        )""")
        self.rows = self.bytes = 0

    def consume(self, page):
        batch = []
        for hit in page:
            row = hit.get("_source") or {}
            p, region, value, body = (_source(row, key) for key in self.rules.fields)
            month = calendar_month(p)
            identifier = _text(value)
            region, body = _text(region), _text(body)
            self.rows += 1
            try:
                self.bytes += sum(len(text.encode("utf-8")) for text in (region, identifier, body) if text is not None)
            except UnicodeError:
                raise ValueError("入库核对遇到无法处理的文本；未返回部分结果") from None
            if self.rows > MAX_ROWS or self.bytes > MAX_BYTES:
                raise ValueError("入库核对完整读数超限，请缩小范围；未返回部分结果")
            batch.append((month, region, identifier, body, int(value is not None and not isinstance(value, str))))
        self.db.executemany("INSERT INTO intake VALUES (?, ?, ?, ?, ?)", batch)

    def close(self):
        self.db.close()

    def finish(self, mid):
        try:
            regional = {m: (n, unique) for m, n, unique in self.db.execute("""
                SELECT month, SUM(n), COUNT(*) FROM (
                    SELECT month, region, identifier, COUNT(*) AS n
                    FROM intake WHERE month <> '' AND region IS NOT NULL AND identifier IS NOT NULL
                    GROUP BY month, region, identifier
                ) GROUP BY month
            """)}
            rows = []
            for month, observed, ids, invalid, missing_region, usable, unique_id, unique_text in self.db.execute("""
                SELECT month, COUNT(*), COUNT(identifier), SUM(invalid_id), SUM(region IS NULL), COUNT(body),
                       COUNT(DISTINCT CASE WHEN month <> '' THEN identifier END),
                       COUNT(DISTINCT CASE WHEN month <> '' THEN body END)
                FROM intake GROUP BY month ORDER BY month = '', month
            """):
                reg_rows, reg_distinct = regional.get(month, (0, None))
                rows.append({"month": month or None, "period_state": "已归月" if month else "账期无法判定",
                             "observed_rows": observed, "valid_id_rows": ids, "invalid_id_rows": invalid,
                             "missing_id_rows": observed - ids - invalid, "missing_region_rows": missing_region,
                             "usable_text_rows": usable, "unusable_text_rows": observed - usable,
                             "distinct_ids": unique_id if month else None, "month_id_excess": ids - unique_id if month else None,
                             "regional_id_rows": reg_rows if month else None, "regional_distinct_ids": reg_distinct,
                             "regional_id_excess": reg_rows - reg_distinct if reg_distinct is not None else None,
                             "distinct_texts": unique_text if month else None,
                             "month_text_excess": usable - unique_text if month else None, **_receipt()})
            known = [r for r in rows if r["month"] is not None]
            def subtotal(key):
                values = [r[key] for r in known if r[key] is not None]
                return sum(values) if values else None

            summary = {name: sum(row[name] for row in rows) for name in COUNTS}
            summary.update({key: subtotal(key) for key in PERIOD_COUNTS})
            observed = summary["observed_rows"]
            known_rows = subtotal("observed_rows") or 0
            summary.update(known_month_rows=known_rows, unknown_month_rows=observed-known_rows,
                           known_month_id_rows=subtotal("valid_id_rows") or 0, known_month_text_rows=subtotal("usable_text_rows") or 0,
                           status="empty" if not observed else "unassigned_month" if known_rows < observed else "complete",
                           status_label="授权范围没有记录" if not observed else "包含未归月记录" if known_rows < observed else "已完整核对",
                           **_receipt())
            return {"id": mid, MODE: True, "intake_month_rows": rows, "intake_summary_rows": [summary]}
        finally:
            self.close()
