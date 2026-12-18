"""Complete scalar parent/child counts, without translating native ES DSL."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from terminator.analysis.portable.definition import AnalysisSpec, Dimension, Measure
from terminator.config.schema import MetricDefinition

_PARAMS = {"title", "scope", "label", "aliases", "required_fields", "field", "size", "sub_agg", "sub_agg_name", "keep_blank"}
_MATRIX_PARAMS = {
    "title", "scope", "label", "aliases", "required_fields",
    "outer_field", "inner_field", "outer_size", "inner_size", "outer_scope", "all_outer", "all_inner",
    "agreement", "hit_fields", "hit_size",
}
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
    outer_size, inner_size = params.get("size", 50), sub.get("size", 50)
    _validate_dimensions(parent, child, outer_size, inner_size, context)
    sub_name = params.get("sub_agg_name", "inner")
    if not isinstance(sub_name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", sub_name) or sub_name in _RESERVED:
        raise ValueError("子分组结果名不能与已有结果字段重名")
    return {"parent": parent, "child": child, "outer_size": outer_size, "inner_size": inner_size, "sub_name": sub_name}


def _validate_dimensions(parent, child, outer_size, inner_size, context: dict) -> None:
    types = context["data_profile"].get("field_types") or {}
    if any(not isinstance(f, str) or types.get(f) not in _SCALARS for f in (parent, child)):
        raise ValueError("父子分组都需要声明为单值关键词或整数，不转换分析型文本、多值或未声明字段")
    if parent == child:
        raise ValueError("本地两级分组需要两个不同的字段")
    if any(type(value) is not int or not 1 <= value <= 200 for value in (outer_size, inner_size)):
        raise ValueError("父子完整分组的配置上限须在 1 至 200 之间")


def matrix_count_params(definition: MetricDefinition, context: dict) -> dict:
    params = definition.params
    if params.get("agreement", False) is not False or definition.inputs or set(params) - _MATRIX_PARAMS:
        raise ValueError("本地分类矩阵仅支持纯计数，不转换一致性审查、记录明细、上游或原生过滤")
    if params.get("scope") not in (None, "all", "current") or params.get("outer_scope") not in (None, "", "present"):
        raise ValueError("本地分类矩阵不转换未声明的期间或固定行域")
    parent, child = params.get("outer_field"), params.get("inner_field")
    outer_size, inner_size = params.get("outer_size", 50), params.get("inner_size", 50)
    _validate_dimensions(parent, child, outer_size, inner_size, context)
    data = context["data_profile"]
    # Old counting-only templates may still request one internal hit source: the native
    # normalizer never consumes it unless agreement is enabled. Never read it locally.
    hit_fields = params.get("hit_fields", [])
    types = data.get("field_types") or {}
    if (not isinstance(hit_fields, list) or len(hit_fields) > 1
            or any(not isinstance(f, str) or types.get(f) not in _SCALARS for f in hit_fields)):
        raise ValueError("本地分类矩阵不会读取样本，只兼容旧纯计数模板的单个已声明标量引用")
    hit_size = params.get("hit_size", 3)
    if type(hit_size) is not int or not 1 <= hit_size <= 10:
        raise ValueError("超出旧纯计数模板的单一占位引用范围，不转换样本配置")
    for key in ("all_outer", "all_inner"):
        values = params.get(key, [])
        if (not isinstance(values, list) or len(values) > 100
                or any(type(label) not in (int, str) or not str(label).strip() for label in values)
                or len(set(map(str, values))) != len(values)):
            raise ValueError("固定矩阵轴需要不重复的明确标量标签，每轴最多 100 个")
    outer_domain = params.get("all_outer") or (data.get("province_names") or {})
    if params.get("outer_scope") != "present" and len(outer_domain) * len(params.get("all_inner", [])) > 10_000:
        raise ValueError("固定矩阵域超过 10000 个单元，请缩小范围")
    return {"parent": parent, "child": child, "outer_size": outer_size, "inner_size": inner_size,
            "sub_name": definition.id + "_inner"}


def two_level_plan(params: dict) -> AnalysisSpec:
    return AnalysisSpec(dimensions=[
        Dimension(key="parent", field=params["parent"]), Dimension(key="child", field=params["child"]),
    ], measures=[Measure(key="count", op="count")])


@dataclass
class _Parent:
    count: int = 0
    children: list[tuple[str | int, int]] = field(default_factory=list)


def two_level_response(definition: MetricDefinition, result: dict, context: dict) -> dict:
    return _complete_response(definition.id, result, two_level_params(definition, context))


def matrix_count_response(definition: MetricDefinition, result: dict, context: dict) -> dict:
    params = matrix_count_params(definition, context)
    if (definition.params.get("outer_scope") == "present"
            and params["outer_size"] * len(definition.params.get("all_inner", [])) > 10_000):
        present = {row["parent"] for row in result["items"] if row["parent"] is not None}
        if len(present) * len(definition.params["all_inner"]) > 10_000:
            raise ValueError("固定矩阵域超过 10000 个单元，请缩小范围")
    return _complete_response(definition.id, result, params)


def _complete_response(metric_id: str, result: dict, params: dict) -> dict:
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
            "aggregations": {metric_id: {"buckets": buckets}}}
