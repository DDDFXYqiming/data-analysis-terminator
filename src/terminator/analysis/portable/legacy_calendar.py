"""Narrow legacy monthly counts on fully described scalar data."""
from __future__ import annotations

import math
import re

from terminator.analysis.portable.definition import AnalysisSpec, Dimension, Measure
from terminator.config.schema import MetricDefinition

_META = {"scope", "label", "aliases", "required_fields", "field", "calendar_interval"}
_RESERVED = {"key", "key_as_string", "doc_count", "__proto__", "prototype", "constructor"}


def month_count_params(definition: MetricDefinition, context: dict) -> dict:
    native = definition.module == "date_histogram_nested"
    params = definition.params
    extras = {"sub_agg", "sub_agg_name"} if native else {"growth_threshold", "anomaly_threshold", "unit_text"}
    if definition.inputs or set(params) - (_META | extras):
        raise ValueError("本地月度计数不转换数值均值、分组趋势、父级或地区关联及原生查询")
    if params.get("calendar_interval", "day" if native else "month") not in ("month", "1M"):
        raise ValueError("本地此指标只支持按月的纯计数")
    data = context["data_profile"]
    types = data.get("field_types") or {}
    period = params.get("field", "timestamp" if native else "created_at")
    if not isinstance(period, str) or types.get(period) != "date":
        raise ValueError("本地此月度计数需要声明的纯日期字段，不转换时间戳或自定义日期映射")
    if data.get("timezone") not in (None, "", "UTC", "+00:00", "-00:00"):
        raise ValueError("本地旧月度计数只支持 UTC 期间，不隐式改写时区")
    if not native:
        for key in ("growth_threshold", "anomaly_threshold"):
            value = params.get(key, 30)
            if type(value) not in (int, float) or not -1e9 <= value <= 1e9 or not math.isfinite(value):
                raise ValueError("月度变化阈值必须是明确有限的数字")
        return {"period": period}
    sub = params.get("sub_agg", {})
    if sub == {} and "sub_agg_name" not in params:
        return {"period": period}
    if not isinstance(sub, dict) or not {"type", "field"} <= set(sub) <= {"type", "field", "size"} or sub["type"] != "terms":
        raise ValueError("本地月内分组只接受一层标量 terms，不转换嵌套子文档或自定义子聚合")
    group, size = sub["field"], sub.get("size", 20)
    if not isinstance(group, str) or types.get(group) != "keyword":
        raise ValueError("月内分组需要声明的单值关键词字段，不转换分析型文本或多值")
    if type(size) is not int or not 1 <= size <= 200:
        raise ValueError("月内完整分组上限必须是 1 至 200 的整数")
    output = params.get("sub_agg_name", "inner")
    if not isinstance(output, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", output) or output in _RESERVED:
        raise ValueError("月内分组结果名称须明确且不能与桶字段重名")
    return {"period": period, "group": group, "size": size, "output": output}


def month_count_plan(params: dict) -> AnalysisSpec:
    dims = [Dimension(key="period", field=params["period"], grain="month")]
    if "group" in params:
        dims.append(Dimension(key="category", field=params["group"]))
    return AnalysisSpec(dimensions=dims, measures=[Measure(key="count", op="count")])


def month_count_totals(result: dict, params: dict) -> tuple[dict[str, int], dict[str, list]]:
    counts: dict[str, int] = {}
    categories: dict[str, list] = {}
    for row in result["items"]:
        period = row["period"]
        if period is None:
            continue
        counts[period] = counts.get(period, 0) + row["count"]
        group = row.get("category")
        if group is not None:
            bucket = categories.setdefault(period, [])
            bucket.append((group, row["count"]))
            if len(bucket) > params["size"]:
                raise ValueError("月内实际分组超过声明上限，原生 ES 截断或分片近似排名不可按全量口径复用")
    return counts, categories
