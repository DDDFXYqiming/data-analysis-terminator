from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "stats_range"
    PARAM_KEYS = (
        "bucket_name",
        "field",
        "ranges",
        "stats_name",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", ""))
        ranges = list(definition.params.get("ranges", []))
        stats_name = str(definition.params.get("stats_name", f"{definition.id}_stats"))
        bucket_name = str(definition.params.get("bucket_name", f"{definition.id}_bucket"))

        aggs: dict[str, Any] = {stats_name: {"stats": {"field": field}}}
        if ranges:
            aggs[bucket_name] = {"range": {"field": field, "ranges": ranges}}

        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": aggs,
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        stats_name = str(definition.params.get("stats_name", f"{definition.id}_stats"))
        bucket_name = str(definition.params.get("bucket_name", f"{definition.id}_bucket"))
        return {
            "id": definition.id,
            "stats": aggs.get(stats_name, {}),
            "buckets": aggs.get(bucket_name, {}).get("buckets", []),
        }

