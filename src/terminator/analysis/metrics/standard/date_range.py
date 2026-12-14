from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "date_range"
    PARAM_KEYS = (
        "field",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", "timestamp"))
        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                "period_min": {"min": {"field": field}},
                "period_max": {"max": {"field": field}},
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        return {
            "id": definition.id,
            "period_min": aggs.get("period_min", {}),
            "period_max": aggs.get("period_max", {}),
        }

