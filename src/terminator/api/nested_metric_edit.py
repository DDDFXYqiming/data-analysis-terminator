"""Edit legacy nested metrics through typed fields, without authoring Elasticsearch DSL."""
from __future__ import annotations

import json
import math

LEVELS = ("sub_agg", "sub2_agg")
KINDS = {
    "terms": {"field", "size"},
    "date_histogram": {"field", "calendar_interval"},
    "stats": {"field"},
    "percentiles": {"field", "percents"},
}
INTERVALS = frozenset({"minute", "hour", "day", "week", "month", "quarter", "year"})
NUMERIC = frozenset({"integer", "number", "float", "double", "long", "short", "byte", "half_float", "scaled_float"})


def _form_value(value):
    if isinstance(value, str):
        try:
            value = json.loads(value) if len(value) <= 24_000 else None
        except (ValueError, RecursionError):
            value = None
    if not isinstance(value, dict):
        raise ValueError("子聚合请使用表单提供的字段、数量或周期")
    return value


def _field_ok(field, kind, fields):
    if not isinstance(field, str) or not field.strip() or field not in fields:
        return False
    field_type = fields[field]
    if kind in {"stats", "percentiles"}:
        return field_type in NUMERIC
    if kind == "date_histogram":
        return field_type in {"date", "datetime"}
    return field_type not in {"date", "datetime", "text"}


def nested_params(params, existing, data, *, allowed_fields):
    old = existing or {}
    types = data.get("field_types") or {}
    fields = {field: types.get(field) for field in allowed_fields}
    out = dict(params)
    if ("field" in params and params["field"] != old.get("field") and
            not _field_ok(params["field"], "terms", fields)):
        raise ValueError("请选择当前字段池中可用于外层分类的非分词字段")
    for level in LEVELS:
        if level not in params:
            continue
        incoming = _form_value(params[level])
        previous = old.get(level) or {}
        if not isinstance(previous, dict):
            raise ValueError("旧子聚合格式无法安全地在表单中修改")
        change = {name: value for name, value in incoming.items() if name not in previous or previous[name] != value}
        if not change and previous:
            out[level] = previous
            continue
        kind = previous.get("type") or incoming.get("type")
        if kind not in KINDS or change.get("type", kind) != kind:
            raise ValueError("旧子聚合类型与自定义规则须保留；表单仅可设置安全类型的字段")
        if change.keys() - (KINDS[kind] | {"type"}):
            raise ValueError("表单不能更改旧子聚合的自定义规则")
        value = {**previous, **change, "type": kind}
        if not _field_ok(value.get("field"), kind, fields):
            raise ValueError("请选择当前字段池中与子聚合类型匹配的字段")
        if kind == "terms" and "size" in change and (type(value["size"]) is not int or not 1 <= value["size"] <= 1000):
            raise ValueError("子分类条数须为 1–1000 的整数")
        if kind == "date_histogram" and "calendar_interval" in change and (
                not isinstance(value["calendar_interval"], str) or value["calendar_interval"] not in INTERVALS):
            raise ValueError("请选择支持的子时间分组周期")
        if kind == "percentiles" and "percents" in change:
            numbers = value["percents"]
            if (not isinstance(numbers, list) or not 1 <= len(numbers) <= 20 or any(
                    type(n) not in (int, float) or not 0 <= n <= 100 or not math.isfinite(n) for n in numbers)
                    or len(numbers) != len(set(numbers))):
                raise ValueError("请选择 1–20 个不重复且在 0–100 之间的分位点")
        out[level] = value
    if not old.get("sub2_agg") and "sub2_agg" in out:
        parent = out.get("sub_agg", old.get("sub_agg")) or {}
        if parent.get("type") not in {"terms", "date_histogram"}:
            raise ValueError("只有分类或时间子分组可新增下一层")
    return out
