"""Typed local implementations of two legacy ES reads; native ES is unchanged."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from terminator.analysis.portable.query import Query, primary_query
from terminator.config.schema import MetricDefinition

_NOTES = {
    "date_range": "本地支持声明的纯日期；不转换 ES 时间戳或自定义映射格式",
    "sample_records": "本地只读取选择的展示字段，须显式排序并使用已验证唯一的末位业务键；不转换 _doc 或附加原生查询",
}
_SCALARS = {"keyword", "string", "integer", "date", "boolean"}
_SORT_TYPES = {"integer", "keyword", "date"}
_META = {"scope", "label", "aliases", "required_fields"}


@dataclass(frozen=True)
class LocalScope:
    query: Query
    projected: tuple[str, ...]
    order: tuple[tuple[str, str], ...] = ()
    limit: int = 0

    @property
    def fields(self) -> set[str]:
        return {*self.projected, *self.query.fields}


def note(name: str) -> str | None:
    return _NOTES.get(name)


def bind_scope(definition: MetricDefinition, context: dict[str, Any]) -> LocalScope | None:
    name = definition.module
    if name not in _NOTES:
        return None
    params = definition.params
    spec = {"field"} if name == "date_range" else {"fields", "size", "sort"}
    if definition.inputs or set(params) - _META - spec:
        raise ValueError("本地范围读取不转换附加原生筛选、未声明的参数或上游绑定")
    if params.get("scope") not in (None, "all", "current"):
        raise ValueError("本地范围读取只接受当前统计期间或显式全量")
    data = context["data_profile"]
    types = data.get("field_types") or {}
    selected = set(data.get("required_fields") or ())
    query = primary_query(context, all_periods=params.get("scope") == "all")
    if name == "date_range":
        field = params.get("field", "timestamp")
        if not isinstance(field, str) or field not in selected or types.get(field) != "date":
            raise ValueError("本地日期范围需要已选择、已声明的纯日期字段，不转换时间戳或 ES 自定义映射")
        return LocalScope(query, (field,))
    fields = params.get("fields")
    if (not isinstance(fields, list) or not 1 <= len(fields) <= 32
            or not all(isinstance(f, str) and f in selected and types.get(f) in _SCALARS for f in fields)
            or len(fields) != len(set(fields))):
        raise ValueError("本地抽样明细只返回 1 至 32 个明确选择、互不重复的标量字段")
    roles = data.get("field_roles")
    if roles is not None and (not isinstance(roles, dict) or any(roles.get(f) != "display" for f in fields)):
        raise ValueError("本地抽样明细不能返回仅用于计算的字段")
    size = params.get("size", 50)
    if type(size) is not int or not 1 <= size <= 200:
        raise ValueError("本地抽样明细每次上限须在 1 至 200 之间")
    raw_order = params.get("sort")
    if not isinstance(raw_order, list) or not 1 <= len(raw_order) <= 4:
        raise ValueError("本地抽样明细必须显式设置确定性排序，不转换 _doc")
    order = []
    for item in raw_order:
        if not isinstance(item, dict) or len(item) != 1:
            raise ValueError("本地抽样明细只支持明确的字段及 asc/desc 排序")
        field, direction = next(iter(item.items()))
        if isinstance(direction, dict) and set(direction) == {"order"}:
            direction = direction["order"]
        if field not in fields or types[field] not in _SORT_TYPES or direction not in ("asc", "desc"):
            raise ValueError("抽样排序只支持已选择展示的单值关键词、整数或纯日期，且须指定 asc/desc")
        order.append((field, direction))
    if len({field for field, _ in order}) != len(order) or data.get("identity_fields") != [order[-1][0]]:
        raise ValueError("本地抽样明细最后一个排序字段须是已声明的单列业务键")
    return LocalScope(query, tuple(fields), tuple(order), size)


def date_aggregation(value: date | None) -> dict[str, Any]:
    if value is None:
        return {"value": None}
    return {"value": float((value - date(1970, 1, 1)).days * 86400000),
            "value_as_string": value.isoformat() + "T00:00:00.000Z"}


def datum(value):
    return value.isoformat() if isinstance(value, date) else value
