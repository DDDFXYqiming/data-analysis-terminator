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
ID_MODE = "duplicate_intake_id_mode"
GROUP_ROWS = "duplicate_intake_group_rows"
TEXT_ONLY = "text_only"
SAFE_INTEGER = "text_or_safe_integer"
SAFE_INTEGER_MAX = 2**53 - 1
MAX_GROUP_BUCKETS = 10_000
GROUP_RESULT = "intake_group_rows"
INPUTS = (MONTH, "province_field", "record_field", "content_field")
TEXT = {"keyword", "string", "text"}
MAX_ROWS = exact_keys.MAX_OBSERVATIONS
MAX_BYTES = exact_keys.MAX_UTF8_BYTES
INVALID_COUNTS = ("id_integer_disabled_rows", "id_unsafe_integer_rows", "id_float_rows",
                  "id_boolean_rows", "id_other_type_rows")
ID_COUNTS = ("observed_rows", "valid_id_rows", "missing_id_rows", "invalid_id_rows",
             "id_converted_integer_rows", *INVALID_COUNTS)
COUNTS = (*ID_COUNTS, "missing_region_rows", "usable_text_rows", "unusable_text_rows")
COVERAGE_FIELDS = ("scan_state", "id_coverage_state", "id_coverage_label", "id_mode")
PERIOD_COUNTS = ("distinct_ids", "month_id_excess", "regional_id_rows", "regional_distinct_ids",
                 "regional_id_excess", "distinct_texts", "month_text_excess")
SUMMARY_COUNTS = ("known_month_rows", "unknown_month_rows", "known_month_id_rows", "known_month_text_rows",
                  "global_distinct_ids", "global_id_excess")
RECEIPT_NOTE = "没有独立实收表回执；不能从工单行、文件名或有记录的地区推断"
PARAMS = {
    MODE: {"type": "boolean", "desc": "按月核对入库行、不同号数和同文余量（只返回计数，不使用模型）"},
    MONTH: {"type": "string", "fieldType": "any", "desc": "入库对账的独立账期字段（年月码或日期）"},
    ID_MODE: {"type": "enum", "options": [TEXT_ONLY, SAFE_INTEGER],
              "desc": "编号解释：仅原文（默认）或显式合并安全 JSON 整数；保留文本前导零"},
    GROUP_ROWS: {"type": "boolean", "desc": "另外发布分月匿名分组的编号覆盖及唯一/重复数"},
}


def enabled(params):
    return params.get(MODE) is True


@dataclass(frozen=True)
class Rules:
    fields: tuple[str, ...]
    id_mode: str = TEXT_ONLY
    group_rows: bool = False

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
        id_mode = params.get(ID_MODE, TEXT_ONLY)
        group_rows = params.get(GROUP_ROWS, False)
        if id_mode not in (TEXT_ONLY, SAFE_INTEGER) or type(group_rows) is not bool:
            raise ValueError("入库核对请选择有效的编号解释，并明确是否发布匿名分组")
        types = data.get("field_types") or {}
        id_types = TEXT | {"integer"} if id_mode == SAFE_INTEGER else TEXT
        if (types.get(fields[0]) not in TEXT | {"date", "datetime"}
                or types.get(fields[2]) not in id_types
                or any(types.get(fields[i]) not in TEXT for i in (1, 3))):
            raise ValueError("入库核对只用本方案已声明账期、文本地区和正文；业务号默认只接受文本，整数须显式启用")
        return cls(fields, id_mode, group_rows)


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


def _identifier(value, mode):
    if value is None or isinstance(value, str):
        return _text(value), None
    if type(value) is bool:
        return None, "id_boolean_rows"
    if type(value) is int:
        if not -SAFE_INTEGER_MAX <= value <= SAFE_INTEGER_MAX:
            return None, "id_unsafe_integer_rows"
        if mode == SAFE_INTEGER:
            return str(value), "id_converted_integer_rows"
        return None, "id_integer_disabled_rows"
    return None, "id_float_rows" if isinstance(value, float) else "id_other_type_rows"


def _count_id(count, identifier, reason):
    count["observed_rows"] += 1
    if reason:
        count[reason] += 1
    if identifier is not None:
        count["valid_id_rows"] += 1
    else:
        count["invalid_id_rows" if reason else "missing_id_rows"] += 1


def _coverage(count, mode):
    observed, valid = count["observed_rows"], count["valid_id_rows"]
    state = "empty" if not observed else "complete" if valid == observed else "partial" if valid else "none"
    label = {"empty": "授权范围没有记录", "complete": "编号全部有效",
             "partial": "仅部分编号有效", "none": "没有可用编号"}[state]
    return dict(scan_state="complete", id_coverage_state=state, id_coverage_label=label, id_mode=mode)


def _receipt():
    return {"received_sheets": None, "receipt_status": "missing_source", "receipt_note": RECEIPT_NOTE}


class Audit:
    def __init__(self, rules, *, profile=None, max_rows=None):
        self.rules = rules
        self.max_rows = MAX_ROWS if max_rows is None else max_rows
        self.keys = exact_keys.ExactKeys(root=exact_keys.profile_scratch(profile))
        self.months = {}
        self.counts = {}
        self.regions = {}
        self.group_counts = {}
        self.rows = self.bytes = 0

    def consume(self, page):
        def keys():
            for hit in page:
                row = hit.get("_source") or {}
                p, region, value, body = (_source(row, key) for key in self.rules.fields)
                month = calendar_month(p)
                identifier, reason = _identifier(value, self.rules.id_mode)
                region, body = _text(region), _text(body)
                self.rows += 1
                try:
                    identifier, region, body = (text.encode("utf-8") if text is not None else None
                                                for text in (identifier, region, body))
                except UnicodeError:
                    raise ValueError("入库核对遇到无法处理的文本；未返回部分结果") from None
                self.bytes += sum(len(text) for text in (identifier, region, body) if text is not None)
                if self.rows > self.max_rows or self.bytes > MAX_BYTES:
                    raise ValueError("入库核对超出完整读取预算，请缩小范围；未返回部分结果")
                group = self.months.setdefault(month, len(self.months) + 1)
                count = self.counts.setdefault(group, Counter())
                _count_id(count, identifier, reason)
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
                if self.rules.group_rows:
                    slot = (month, region)
                    if slot not in self.regions:
                        if len(self.regions) >= MAX_GROUP_BUCKETS:
                            raise ValueError("入库核对匿名分组超过输出上限；未返回部分结果，请缩小范围")
                        self.regions[slot] = len(self.regions) + 1
                    bucket = self.regions[slot]
                    group_count = self.group_counts.setdefault(bucket, Counter())
                    _count_id(group_count, identifier, reason)
                    if identifier is not None:
                        yield bucket, 3, identifier, 1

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
                             **{name: counts[name] for name in COUNTS}, **_coverage(counts, self.rules.id_mode),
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
            coverage = _coverage(summary, self.rules.id_mode)
            if not observed:
                status, label = "empty", "授权范围没有记录"
            elif known_rows < observed:
                status, label = "unassigned_month", "扫描完整；包含未归月记录"
            elif coverage["id_coverage_state"] != "complete":
                status, label = "incomplete_identifiers", "扫描完整；" + coverage["id_coverage_label"]
            else:
                status, label = "complete", "已完整核对"
            if status == "unassigned_month" and coverage["id_coverage_state"] != "complete":
                label += "；" + coverage["id_coverage_label"]
            summary.update(known_month_rows=known_rows, unknown_month_rows=observed-known_rows,
                           known_month_id_rows=subtotal("valid_id_rows") or 0, known_month_text_rows=subtotal("usable_text_rows") or 0,
                           global_distinct_ids=global_unique, global_id_excess=summary["valid_id_rows"] - global_unique,
                           status=status, status_label=label, **coverage, **_receipt())
            data = {"id": mid, MODE: True, "intake_month_rows": rows, "intake_summary_rows": [summary]}
            if self.rules.group_rows:
                labels = {key: f"R{i:05d}" for i, key in enumerate(
                    sorted({key for _, key in self.regions if key is not None}), 1)}
                groups = []
                for month, region in sorted(self.regions, key=lambda slot: (not slot[0], slot[0], slot[1] is None, slot[1] or b"")):
                    bucket = self.regions[month, region]
                    count = self.group_counts[bucket]
                    unique, _ = totals.get((bucket, 3), (0, 0))
                    groups.append({"month": month or None, "group_id": labels.get(region),
                                   **{key: count[key] for key in ID_COUNTS},
                                   "distinct_ids": unique, "id_excess": count["valid_id_rows"] - unique,
                                   **_coverage(count, self.rules.id_mode)})
                data[GROUP_RESULT] = groups
            return data
