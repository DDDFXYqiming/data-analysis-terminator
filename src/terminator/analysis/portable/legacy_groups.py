"""Complete scalar parent/child counts, without translating native ES DSL."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from terminator.analysis.portable.definition import AnalysisSpec, Dimension, Measure
from terminator.config.schema import MetricDefinition

_PARAMS = {"title", "scope", "label", "aliases", "required_fields", "field", "size", "sub_agg", "sub_agg_name", "keep_blank"}
_RESERVED = {"key", "key_as_string", "count", "doc_count", "constructor", "prototype"}
_SCALARS = {"keyword", "integer"}


def two_level_params(definition: MetricDefinition, context: dict) -> dict:
    params = definition.params
    if definition.inputs or set(params) - _PARAMS:
        raise ValueError("本地两级标量分组不转换原生筛选、排除项、第三层或上游结果")
    if params.get("scope") not in (None, "current", "all"):
        raise ValueError("本地两级分组只接受当前统计期间或显式全量")
    if params.get("keep_blank", False) is not False:
        raise ValueError("本地导入将空白归为空值，不转换保留原生空白词条的设置")
    sub = params.get("sub_agg")
    if not isinstance(sub, dict) or not {"type", "field"} <= set(sub) <= {"type", "field", "size"} or sub["type"] != "terms":
        raise ValueError("本地只支持两层标量 terms，不转换原生嵌套子文档、均值、分位或自定义聚合")
    parent, child = params.get("field"), sub["field"]
    types = context["data_profile"].get("field_types") or {}
    if any(not isinstance(f, str) or types.get(f) not in _SCALARS for f in (parent, child)):
        raise ValueError("父子分组都需要声明为单值关键词或整数，不转换分析型文本、多值或未声明字段")
    if parent == child:
        raise ValueError("本地两级分组需要两个不同的字段")
    outer_size, inner_size = params.get("size", 50), sub.get("size", 50)
    if any(type(value) is not int or not 1 <= value <= 200 for value in (outer_size, inner_size)):
        raise ValueError("父子完整分组的配置上限须在 1 至 200 之间")
    sub_name = params.get("sub_agg_name", "inner")
    if not isinstance(sub_name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", sub_name) or sub_name in _RESERVED:
        raise ValueError("子分组结果名不能与已有结果字段重名")
    return {"parent": parent, "child": child, "outer_size": outer_size, "inner_size": inner_size, "sub_name": sub_name}


def two_level_plan(params: dict) -> AnalysisSpec:
    return AnalysisSpec(dimensions=[
        Dimension(key="parent", field=params["parent"]), Dimension(key="child", field=params["child"]),
    ], measures=[Measure(key="count", op="count")])


@dataclass
class _Parent:
    count: int = 0
    children: list[tuple[str | int, int]] = field(default_factory=list)


def two_level_response(definition: MetricDefinition, result: dict, context: dict) -> dict:
    params = two_level_params(definition, context)
    parents: dict[str | int, _Parent] = {}
    for row in result["items"]:
        parent, child, count = row["parent"], row["child"], row["count"]
        # Missing parents belong to the authorized total, but cannot become a terms bucket.
        if parent is None:
            continue
        current = parents.get(parent)
        if current is None:
            if len(parents) >= params["outer_size"]:
                raise ValueError("实际父分组超过完整上限，不使用原生截断或分片近似排名")
            parents[parent] = current = _Parent()
        current.count += count
        if child is not None:
            if len(current.children) >= params["inner_size"]:
                raise ValueError("实际子分组超过完整上限，不使用原生截断或分片近似排名")
            current.children.append((child, count))
    buckets = []
    for key, parent in sorted(parents.items(), key=lambda item: (-item[1].count, item[0])):
        children = [{"key": label, "doc_count": count} for label, count in
                    sorted(parent.children, key=lambda item: (-item[1], item[0]))]
        buckets.append({"key": key, "doc_count": parent.count, params["sub_name"]: {
            "buckets": children, "doc_count_error_upper_bound": 0, "sum_other_doc_count": 0,
        }})
    return {"hits": {"total": {"value": result["total"], "relation": "eq"}},
            "aggregations": {definition.id: {"buckets": buckets}}}
