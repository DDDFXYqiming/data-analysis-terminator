from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "monthly_comparison"
    PARAM_KEYS = (
        "field",
        "breakdowns",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", "timestamp"))
        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "date_histogram": {"field": field, "calendar_interval": "month", "format": "yyyy-MM"},
                    "aggs": {
                        name: {"terms": {"field": item["field"], "size": int(item.get("size", 20))}}
                        for name, item in (definition.params.get("breakdowns") or {}).items()
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        buckets = aggs.get(definition.id, {}).get("buckets", [])
        return {"id": definition.id, "buckets": buckets}

