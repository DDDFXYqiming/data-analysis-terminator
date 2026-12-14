from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "top_hits_by_term"
    PARAM_KEYS = (
        "group_field",
        "source_fields",
        "top_size",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        group_field = str(definition.params.get("group_field", "category"))
        top_size = int(definition.params.get("top_size", 3))
        source_fields = list(definition.params.get("source_fields", ["content", "summary", "category", "excerpt"]))

        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": group_field, "size": 20},
                    "aggs": {
                        "samples": {
                            "top_hits": {"size": top_size, "_source": source_fields}
                        }
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        buckets = aggs.get(definition.id, {}).get("buckets", [])
        for bucket in buckets:
            samples_raw = bucket.get("samples", {})
            if isinstance(samples_raw, dict) and "hits" in samples_raw:
                hits_list = samples_raw["hits"].get("hits", [])
                bucket["samples"] = [hit.get("_source", {}) for hit in hits_list]
        return {"id": definition.id, "buckets": buckets}

