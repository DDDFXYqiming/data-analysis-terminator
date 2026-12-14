from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "nested_top_hits"
    PARAM_KEYS = (
        "inner_field",
        "inner_size",
        "outer_field",
        "outer_size",
        "source_fields",
        "top_size",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        outer_field = str(definition.params.get("outer_field", "category"))
        inner_field = str(definition.params.get("inner_field", "subcategory"))
        outer_size = int(definition.params.get("outer_size", 20))
        inner_size = int(definition.params.get("inner_size", 10))
        top_size = int(definition.params.get("top_size", 1))
        source_fields = list(definition.params.get("source_fields", ["content", "summary", "category", "excerpt"]))

        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": outer_field, "size": outer_size},
                    "aggs": {
                        "inner": {
                            "terms": {"field": inner_field, "size": inner_size},
                            "aggs": {
                                "samples": {
                                    "top_hits": {"size": top_size, "_source": source_fields}
                                }
                            },
                        }
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        buckets = aggs.get(definition.id, {}).get("buckets", [])
        mapping = {}
        for b in buckets:
            inner_buckets = b.get("inner", {}).get("buckets", [])
            inner_map = {}
            for ib in inner_buckets:
                samples_raw = ib.get("samples", {})
                if isinstance(samples_raw, dict) and "hits" in samples_raw:
                    hits_list = samples_raw["hits"].get("hits", [])
                    inner_map[ib["key"]] = [hit.get("_source", {}) for hit in hits_list]
                else:
                    inner_map[ib["key"]] = []
            mapping[b["key"]] = inner_map
        return {"id": definition.id, "mapping": mapping}

