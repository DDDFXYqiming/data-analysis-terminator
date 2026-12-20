from __future__ import annotations

from datetime import date, datetime
from math import isfinite
from typing import Any

from terminator.data.legacy_compact_datetime import compact_clock

_TYPES = {
    "date": "keyword",
    "elapsed_hours": "number",
    "threshold": "integer",
    "lookup": "keyword",
    "hour_range": "keyword",
    "weekday": "keyword",
    "quarter": "keyword",
}


def _date(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if (compact := compact_clock(value)) is not None:
        return compact
    text = str(value or "").strip().removesuffix(".0").replace("T", " ", 1)
    try:
        if text.isdigit() and len(text) in (8, 14):
            if not text.isascii():
                return datetime.strptime(text, "%Y%m%d" if len(text) == 8 else "%Y%m%d%H%M%S")
            iso = f"{text[:4]}-{text[4:6]}-{text[6:8]}"
            if len(text) == 14:
                iso += f"T{text[8:10]}:{text[10:12]}:{text[12:]}"
            return datetime.fromisoformat(iso)
        return datetime.fromisoformat(text[:19])
    except ValueError:
        return None


def _validate(field: str, rule: dict[str, Any], known: set[str], pending: set[str]) -> None:
    if not isinstance(rule, dict) or rule.get("op") not in _TYPES:
        raise ValueError(f"派生字段 {field} 缺少有效的 op")
    op = rule["op"]
    for key in ("source", "end") if op == "elapsed_hours" else ("source",):
        source = rule.get(key)
        if not isinstance(source, str) or not source.strip():
            raise ValueError(f"派生字段 {field} 缺少 {key}")
        if source in pending and source not in known:
            raise ValueError(f"派生字段 {field} 引用了尚未计算的 {source}")
    if op == "lookup" and not isinstance(rule.get("values"), dict):
        raise ValueError(f"派生字段 {field} 的 values 必须是映射")
    if op == "weekday" and (not isinstance(rule.get("labels"), list) or len(rule["labels"]) != 7):
        raise ValueError(f"派生字段 {field} 需要周一至周日的七个标签")
    if op == "threshold":
        limit = rule.get("limit")
        if not isinstance(limit, (int, float)) or isinstance(limit, bool) or not isfinite(limit):
            raise ValueError(f"派生字段 {field} 需要有效的阈值")
    if op == "hour_range":
        ranges = rule.get("ranges")
        if not isinstance(ranges, list) or not ranges:
            raise ValueError(f"派生字段 {field} 的 ranges 必须是非空列表")
        for span in ranges:
            if not isinstance(span, dict) or "label" not in span or not 0 <= int(span.get("start", 0)) < int(span.get("end", 24)) <= 24:
                raise ValueError(f"派生字段 {field} 的时段无效")


class DerivedFields:
    def __init__(self, profile: dict[str, Any]):
        self.rules = profile.get("derived_fields", {})
        if not isinstance(self.rules, dict):
            raise ValueError("derived_fields 必须按计算顺序声明字段映射")
        known = set(profile.get("required_fields") or ()) | set((profile.get("field_aliases") or {}).values())
        self.types = {}
        pending = set(self.rules)
        for name, rule in self.rules.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("派生字段名不能为空")
            _validate(name, rule, known, pending)
            self.types[name] = _TYPES[rule["op"]]
            known.add(name)
            pending.remove(name)

    def apply(self, record: dict[str, Any], *, provided_only: bool = False) -> dict[str, Any]:
        if not self.rules:
            return record
        row = dict(record)
        dates: dict[str, datetime | None] = {}

        def parsed(field: str) -> datetime | None:
            if field not in dates:
                dates[field] = _date(row.get(field))
            return dates[field]

        for name, rule in self.rules.items():
            source = rule["source"]
            op = rule["op"]
            if provided_only and (source not in row or op == "elapsed_hours" and rule["end"] not in row):
                # An omitted source is different from one explicitly provided empty.
                # Also keep dependent derived fields from treating this skipped value as supplied.
                row.pop(name, None)
                continue
            value = row.get(source)
            result = rule.get("default")
            if op == "lookup":
                key = str(value).strip() if value is not None else ""
                result = rule["values"].get(key, result)
            elif op == "threshold":
                result = int(value is not None and float(value) > rule["limit"])
            elif (start := parsed(source)) is not None:
                if op == "date":
                    fmt = rule.get("format", "%Y-%m-%d %H:%M:%S")
                    if fmt == "%Y-%m-%d %H:%M:%S" and start.year >= 1000:
                        result = start.isoformat(" ", timespec="seconds")
                    elif fmt == "%Y-%m" and start.year >= 1000:
                        result = start.date().isoformat()[:7]
                    else:
                        result = start.strftime(fmt)
                elif op == "elapsed_hours":
                    end = parsed(rule["end"])
                    if end is not None and end >= start:
                        result = round((end - start).total_seconds() / 3600, 4)
                elif op == "weekday":
                    result = rule["labels"][start.weekday()]
                elif op == "quarter":
                    result = f"Q{(start.month - 1) // 3 + 1}"
                elif op == "hour_range":
                    for span in rule["ranges"]:
                        if int(span.get("start", 0)) <= start.hour < int(span.get("end", 24)):
                            result = span["label"]
                            break
            row[name] = result
            dates.pop(name, None)
        return row
