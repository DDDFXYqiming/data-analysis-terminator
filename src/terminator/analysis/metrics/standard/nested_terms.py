from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "nested_terms"
    PARAM_KEYS = (
        "inner_field",
        "inner_size",
        "outer_field",
        "outer_size",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        outer_field = str(definition.params.get("outer_field", ""))
        inner_field = str(definition.params.get("inner_field", ""))
        outer_size = int(definition.params.get("outer_size", 50))
        inner_size = int(definition.params.get("inner_size", 50))
        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": outer_field, "size": outer_size},
                    "aggs": {"inner": {"terms": {"field": inner_field, "size": inner_size}}},
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        buckets = aggs.get(definition.id, {}).get("buckets", [])
        mapping = {}
        for b in buckets:
            inner_buckets = b.get("inner", {}).get("buckets", [])
            mapping[b["key"]] = [{"key": ib["key"], "count": ib["doc_count"]} for ib in inner_buckets]
        return {"id": definition.id, "mapping": mapping}

