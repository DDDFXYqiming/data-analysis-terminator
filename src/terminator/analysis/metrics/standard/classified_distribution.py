from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "classified_distribution"
    PARAM_KEYS = (
        "field",
        "size",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", ""))
        size = int(definition.params.get("size", 100))
        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {definition.id: {"terms": {"field": field, "size": size}}},
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        buckets = aggs.get(definition.id, {}).get("buckets", [])
        items = [{"key": b["key"], "count": b["doc_count"]} for b in buckets]
        return {"id": definition.id, "items": items, "totals": {"paid": 0, "nonpaid": 0}}

