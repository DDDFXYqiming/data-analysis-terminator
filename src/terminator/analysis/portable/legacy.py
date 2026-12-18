"""Explicit adapters for scalar local files; the original Elasticsearch queries stay untouched."""
from __future__ import annotations

from typing import Any, Callable, NamedTuple

from terminator.analysis.portable.definition import AnalysisSpec, Condition, Dimension, Measure, Sort
from terminator.config.schema import MetricDefinition


class LegacyAdapter(NamedTuple):
    plan: Callable[[dict[str, Any]], AnalysisSpec]
    response: Callable[[MetricDefinition, dict[str, Any]], dict[str, Any]]
    note: str


def _total_plan(params: dict) -> AnalysisSpec:
    return AnalysisSpec(measures=[Measure(key="records", op="count")])


def _filter_plan(params: dict) -> AnalysisSpec:
    field = params.get("field")
    op = params.get("operator", "missing")
    if op == "range":
        raw = params.get("range")
        if not isinstance(raw, dict) or not raw or not set(raw) <= {"gt", "gte", "lt", "lte"}:
            raise ValueError("本地范围统计只接受 gt/gte/lt/lte 边界，不支持 Elasticsearch 原生参数")
        conditions = [Condition(field=field, op=bound, value=value) for bound, value in raw.items()]
    elif op in ("missing", "exists", "term"):
        conditions = [Condition(field=field, op={"missing": "is_null", "exists": "not_null", "term": "eq"}[op],
                                value=params.get("value") if op == "term" else None)]
    else:
        raise ValueError("本地条件计数只支持有值、缺失、精确匹配、范围")
    # The condition applies only to the numerator. Total remains the whole permitted period.
    return AnalysisSpec(measures=[Measure(key="matching", op="count", where=conditions)])


def _terms_plan(params: dict) -> AnalysisSpec:
    if params.get("base_filter") is not None or params.get("exclude"):
        raise ValueError("本地字段分组不支持原生 ES 筛选或排除值，请用通用聚合明确配置筛选")
    size = params.get("size", 50)
    if type(size) is not int or not 1 <= size <= 100_000:
        raise ValueError("本地字段分组的显示数量须为 1 至 100000 的整数")
    return AnalysisSpec(dimensions=[Dimension(key="key", field=params.get("field"))],
                        measures=[Measure(key="count", op="count")],
                        sort=[Sort(key="count", order="desc")])


def _hits(result: dict) -> dict:
    return {"total": {"value": result["total"], "relation": "eq"}}


def _total_response(definition: MetricDefinition, result: dict) -> dict:
    return {"hits": _hits(result)}


def _filter_response(definition: MetricDefinition, result: dict) -> dict:
    rows = result["items"]
    return {"hits": _hits(result), "aggregations": {
        definition.id: {"doc_count": rows[0]["matching"] if rows else 0},
    }}


def _terms_response(definition: MetricDefinition, result: dict) -> dict:
    # Missing values are not legacy terms buckets, but still count in the denominator.
    size = definition.params.get("size", 50)
    ranked = [row for row in result["items"] if row["key"] is not None]
    return {"hits": _hits(result), "aggregations": {definition.id: {
        "buckets": [{"key": row["key"], "doc_count": row["count"]} for row in ranked[:size]],
        "sum_other_doc_count": sum(row["count"] for row in ranked[size:]),
        "doc_count_error_upper_bound": 0,
    }}}


LOCAL_ADAPTERS = {
    "count_total": LegacyAdapter(_total_plan, _total_response, "本地按当前统计范围统计记录行数"),
    "filter_count": LegacyAdapter(_filter_plan, _filter_response, "本地按声明的单值字段统计有值、缺失、精确匹配或范围"),
    "terms_distribution": LegacyAdapter(_terms_plan, _terms_response, "本地支持单值文本或整数的分组、排名和占比，不支持原生 ES 筛选或排除值"),
}
