from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._categories import category_counts, category_filters
from terminator.config.schema import MetricDefinition


class Module:
    module = "emotion_dist"
    PARAM_KEYS = ("category_field", "field", "reference_value", "size", "target_value")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": params.get("field", "emotion"), "size": int(params.get("size", 20))},
                    "aggs": category_filters(params),
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict:
        buckets = response.get("aggregations", {}).get(definition.id, {}).get("buckets", [])
        items = [{"emotion": b["key"], "count": b["doc_count"], **category_counts(b)} for b in buckets]
        total = sum(item["count"] for item in items)
        for item in items:
            item["pct"] = round(item["count"] / total * 100, 1) if total else 0.0
        return {"id": definition.id, "items": items, "total": total}
