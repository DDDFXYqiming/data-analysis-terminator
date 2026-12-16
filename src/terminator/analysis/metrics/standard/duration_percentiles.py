from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "duration_percentiles"
    PARAM_KEYS = (
        "field",
        "percents",
    )

    PARAM_SCHEMA = {
        "field": {"type": "string", "desc": "数值时长字段（分钟）", "required": True},
        "percents": {
            "type": "array", "itemType": "number", "desc": "分位数（0–100）",
            "formOmit": "留空沿用后端默认的第 50 和第 95 百分位",
        },
    }

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", "duration_minutes"))
        percents = list(definition.params.get("percents", [50, 95]))
        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                f"{definition.id}_stats": {"stats": {"field": field}},
                f"{definition.id}_percentiles": {"percentiles": {"field": field, "percents": percents}},
                f"{definition.id}_over_24h": {"filter": {"range": {field: {"gt": 1440}}}},
                f"{definition.id}_over_48h": {"filter": {"range": {field: {"gt": 2880}}}},
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        return {
            "id": definition.id,
            "stats": aggs.get(f"{definition.id}_stats", {}),
            "percentiles": aggs.get(f"{definition.id}_percentiles", {}).get("values", {}),
            "over_24h": aggs.get(f"{definition.id}_over_24h", {}),
            "over_48h": aggs.get(f"{definition.id}_over_48h", {}),
        }

