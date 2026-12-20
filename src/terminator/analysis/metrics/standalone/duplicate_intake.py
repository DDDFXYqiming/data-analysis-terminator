"""Exact monthly intake reconciliation, without disclosing raw IDs or text."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re

from terminator.analysis.metrics.standalone.duplicate_exact import calendar_month
from terminator.analysis.metrics.standalone.similar_review import enabled as similarity_enabled
from terminator.analysis.portable import exact_keys

MODE = "duplicate_intake_audit"
MONTH = "duplicate_intake_month_field"
INPUTS = (MONTH, "province_field", "record_field", "content_field")
TEXT = {"keyword", "string", "text"}
MAX_ROWS = exact_keys.MAX_OBSERVATIONS
MAX_BYTES = exact_keys.MAX_UTF8_BYTES
COUNTS = ("observed_rows", "valid_id_rows", "missing_id_rows", "invalid_id_rows", "missing_region_rows",
          "usable_text_rows", "unusable_text_rows")
PERIOD_COUNTS = ("distinct_ids", "month_id_excess", "regional_id_rows", "regional_distinct_ids",
                 "regional_id_excess", "distinct_texts", "month_text_excess")
SUMMARY_COUNTS = ("known_month_rows", "unknown_month_rows", "known_month_id_rows", "known_month_text_rows",
                  "global_distinct_ids", "global_id_excess")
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
    def __init__(self, rules, *, profile=None):
        self.rules = rules
        self.keys = exact_keys.ExactKeys(root=exact_keys.profile_scratch(profile))
        self.months = {}
        self.counts = {}
        self.rows = self.bytes = 0

    def consume(self, page):
        def keys():
            for hit in page:
                row = hit.get("_source") or {}
                p, region, value, body = (_source(row, key) for key in self.rules.fields)
                month = calendar_month(p)
                identifier, region, body = (_text(val) for val in (value, region, body))
                self.rows += 1
                try:
                    identifier, region, body = (text.encode("utf-8") if text is not None else None
                                                for text in (identifier, region, body))
                except UnicodeError:
                    raise ValueError("入库核对遇到无法处理的文本；未返回部分结果") from None
                self.bytes += sum(len(text) for text in (identifier, region, body) if text is not None)
                if self.rows > MAX_ROWS or self.bytes > MAX_BYTES:
                    raise ValueError("入库核对超出完整读取预算，请缩小范围；未返回部分结果")
                group = self.months.setdefault(month, len(self.months) + 1)
                invalid = value is not None and not isinstance(value, str)
                count = self.counts.setdefault(group, Counter())
                count["observed_rows"] += 1
                count["valid_id_rows"] += identifier is not None
                count["invalid_id_rows"] += invalid
                count["missing_id_rows"] += identifier is None and not invalid
                count["missing_region_rows"] += region is None
                count["usable_text_rows"] += body is not None
                count["unusable_text_rows"] += body is None
                if identifier is not None:
                    yield 0, 0, identifier, 1  # All in-scope records, including unknown months.
                    if month:
                        yield group, 0, identifier, 1
                        if region is not None:
                            # Prefix length removes delimiter and encoding ambiguity.
                            yield group, 1, len(region).to_bytes(8, "big") + region + identifier, 1
                if month and body is not None:
                    yield group, 2, body, 1

        try:
            self.keys.add(keys())
        except BaseException:
            self.keys.cleanup_after_error()
            raise

    def close(self):
        self.keys.close()

    def finish(self, mid):
        with self.keys:
            totals = {(group, family): (distinct, weight)
                      for group, family, distinct, weight, _ in self.keys.totals()}
            rows = []
            for month in sorted(self.months, key=lambda name: (not name, name)):
                group = self.months[month]
                counts = self.counts[group]
                unique_id, _ = totals.get((group, 0), (0, 0))
                reg_distinct, reg_rows = totals.get((group, 1), (None, 0))
                unique_text, _ = totals.get((group, 2), (0, 0))
                rows.append({"month": month or None, "period_state": "已归月" if month else "账期无法判定",
                             **{name: counts[name] for name in COUNTS},
                             "distinct_ids": unique_id if month else None,
                             "month_id_excess": counts["valid_id_rows"] - unique_id if month else None,
                             "regional_id_rows": reg_rows if month else None, "regional_distinct_ids": reg_distinct,
                             "regional_id_excess": reg_rows - reg_distinct if reg_distinct is not None else None,
                             "distinct_texts": unique_text if month else None,
                             "month_text_excess": counts["usable_text_rows"] - unique_text if month else None,
                             **_receipt()})
            known = [r for r in rows if r["month"] is not None]

            def subtotal(key):
                values = [r[key] for r in known if r[key] is not None]
                return sum(values) if values else None

            summary = {name: sum(row[name] for row in rows) for name in COUNTS}
            summary.update({key: subtotal(key) for key in PERIOD_COUNTS})
            global_unique, _ = totals.get((0, 0), (0, 0))
            observed = summary["observed_rows"]
            known_rows = subtotal("observed_rows") or 0
            summary.update(known_month_rows=known_rows, unknown_month_rows=observed-known_rows,
                           known_month_id_rows=subtotal("valid_id_rows") or 0, known_month_text_rows=subtotal("usable_text_rows") or 0,
                           global_distinct_ids=global_unique, global_id_excess=summary["valid_id_rows"] - global_unique,
                           status="empty" if not observed else "unassigned_month" if known_rows < observed else "complete",
                           status_label="授权范围没有记录" if not observed else "包含未归月记录" if known_rows < observed else "已完整核对",
                           **_receipt())
            return {"id": mid, MODE: True, "intake_month_rows": rows, "intake_summary_rows": [summary]}
