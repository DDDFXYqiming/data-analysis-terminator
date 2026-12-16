from __future__ import annotations

from typing import Any

from terminator.analysis.portable import AnalysisSpec
from terminator.config.schema import MetricDefinition
from terminator.analysis.portable.definition import measure_catalog


class Module:
    module = "aggregate"
    PARAM_SCHEMA = {
        "dataset": {"type": "string", "desc": "固定为 current，使用当前方案的数据集"},
        "timezone": {"type": "string", "desc": "沿用方案时区，或指定 UTC / 固定偏移"},
        "dimensions": {"type": "array", "desc": "分组字段与时间粒度"},
        "measures": {"type": "array", "rules": measure_catalog(), "required": True, "desc": "计数、条件统计、去重、分位数、离散程度或加权统计"},
        "filters": {"type": "array", "desc": "需同时满足的条件"},
        "period": {"type": "object", "desc": "日期范围，含起始值，不含结束值"},
        "sort": {"type": "array", "desc": "按结果字段排序，空值排在最后"},
        "limit": {"type": "integer", "desc": "排序后最多展示的分组数"},
        "full_group_totals": {"type": "boolean", "desc": "按完整分组计算可加度量合计，独立于展示上限"},
    }
    PARAM_KEYS = tuple(PARAM_SCHEMA)

    def build_analysis(self, definition: MetricDefinition) -> AnalysisSpec:
        if definition.inputs:
            raise ValueError("aggregate 只能读当前方案数据，派生请使用独立模块")
        return AnalysisSpec.model_validate({k:v for k,v in definition.params.items() if k not in {"title", "desc"}})

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        items = response.get("items")
        if response.get("dimensions") == [] and isinstance(items, list) and len(items) == 1:
            return {**response, "values": dict(items[0])}
        return response
