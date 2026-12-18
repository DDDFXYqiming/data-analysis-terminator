"""Recognize only the legacy count-filter shapes expressible in the typed plan."""
from __future__ import annotations

import re

from terminator.analysis.portable.definition import Condition, NUMERIC, literal
from terminator.config.schema import MetricDefinition

_COMPARABLE = {"keyword", "boolean", "integer", "date"}
_SUPPORTED = _COMPARABLE | NUMERIC
_RANGE_KEYS = {"gt", "gte", "lt", "lte"}
_RESERVED = {"id", "total", "__proto__", "prototype", "constructor"}


def _condition(field: str, op: str, data: dict, value=None) -> Condition:
    kind = data.get(field)
    if kind not in _SUPPORTED:
        raise ValueError(
            f"本地多条件统计字段「{field}」必须是已声明的单值关键词、布尔、数值或纯日期；"
            "不支持分析型文本、多值或未声明字段"
        )
    if op not in ("is_null", "not_null"):
        if kind not in _COMPARABLE:
            raise ValueError("小数仅支持有值/缺失；原生 ES 数值精度和零值比较未声明一致")
        for item in value if isinstance(value, list) else [value]:
            if kind == "keyword" and (not isinstance(item, str) or not item or item != item.strip()):
                raise ValueError("关键词匹配必须使用明确、非空且无首尾空白的值")
            if kind == "date" and (not isinstance(item, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", item)):
                raise ValueError("纯日期边界须使用 YYYY-MM-DD，不支持相对日期或原生 ES 格式")
            literal(item, kind)
    return Condition(field=field, op=op, value=value)


def _exists(expr: object, data: dict, *, missing=False) -> Condition:
    if not isinstance(expr, dict) or set(expr) != {"field"} or not isinstance(expr["field"], str):
        raise ValueError("存在性检查只接受单值字段名")
    return _condition(expr["field"], "is_null" if missing else "not_null", data)


def _clauses(expr: object, fields: dict, depth=0) -> list[Condition]:
    if depth > 4 or not isinstance(expr, dict) or len(expr) != 1:
        raise ValueError("本地不支持这个原生 ES 组合，仅可用明确定义的单值条件")
    name, entry = next(iter(expr.items()))
    if name == "match_all" and entry == {} and depth == 0:
        return []
    if name == "exists":
        return [_exists(entry, fields)]
    if name in ("term", "terms", "range") and isinstance(entry, dict) and len(entry) == 1:
        key, arg = next(iter(entry.items()))
        if name == "term" and not isinstance(arg, (list, dict)):
            return [_condition(key, "eq", fields, arg)]
        if (name == "terms" and isinstance(arg, list) and 1 <= len(arg) <= 500
                and not any(isinstance(x, (dict, list)) for x in arg)):
            return [_condition(key, "in", fields, arg)]
        if name == "range" and isinstance(arg, dict) and arg and set(arg) <= _RANGE_KEYS:
            if fields.get(key) not in {"integer", "date"}:
                raise ValueError("范围只接受已声明的单值整数或纯日期；小数边界、日期时间和原生格式不转换")
            if {"gt", "gte"} <= set(arg) or {"lt", "lte"} <= set(arg):
                raise ValueError("同一范围只允许各声明一个起止边界")
            if any(isinstance(v, (dict, list)) for v in arg.values()):
                return _reject()
            return [_condition(key, op, fields, value) for op, value in arg.items()]
    if name == "bool" and isinstance(entry, dict) and len(entry) == 1:
        if "filter" in entry:
            clauses = entry["filter"]
            if isinstance(clauses, dict):
                clauses = [clauses]
            if not isinstance(clauses, list) or not 1 <= len(clauses) <= 16:
                raise ValueError("合取须有 1 至 16 个明确条件")
            acc = []
            for item in clauses:
                acc.extend(_clauses(item, fields, depth + 1))
                if len(acc) > 16:
                    raise ValueError("每组最多 16 个实际筛选条件")
            return acc
        if "must_not" in entry:
            clause = entry["must_not"]
            if isinstance(clause, list) and len(clause) == 1:
                clause = clause[0]
            if isinstance(clause, dict) and set(clause) == {"exists"}:
                return [_exists(clause["exists"], fields, missing=True)]
    return _reject()


def _reject():
    raise ValueError("本地不支持此原生 ES 筛选；只接受明确的等值/集合、范围、存在/缺失和合取")


def segment_params(definition: MetricDefinition, context: dict) -> dict:
    if definition.inputs or set(definition.params) - {"filters", "scope", "label", "aliases", "required_fields"}:
        raise ValueError("本地多条件统计不读取上游或额外查询参数")
    raw = definition.params.get("filters")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 24:
        raise ValueError("本地多条件统计须声明 1 至 24 个互不相同的组")
    types = context["data_profile"].get("field_types") or {}
    names, groups = set(), []
    for spec in raw:
        if not isinstance(spec, dict) or set(spec) != {"name", "filter"}:
            raise ValueError("每组需要明确的名称和条件；全量请显式填写 match_all")
        name = spec["name"]
        if (not isinstance(name, str) or not 1 <= len(name) <= 80 or not name.strip() or name != name.strip()
                or name in _RESERVED or name in names or any(c in name for c in ".[]\r\n\t")):
            raise ValueError("统计组名称须互不重复，并且不能与既有结果字段冲突")
        names.add(name)
        groups.append((name, _clauses(spec["filter"], types)))
    return {"groups": groups}
