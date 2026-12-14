from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "filters"
    PARAM_KEYS = (
        "filters",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        filters = list(definition.params.get("filters", []))
        aggs = {}
        for f in filters:
            name = f.get("name", "unknown")
            aggs[name] = {"filter": f.get("filter", {"match_all": {}})}

        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": aggs,
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        total = response.get("hits", {}).get("total", {}).get("value", 0)
        result: dict[str, Any] = {"id": definition.id, "total": total}
        for spec in definition.params.get("filters", []):
            name = spec.get("name", "unknown")
            item = dict(aggs.get(name) or {"doc_count": 0})
            if total:
                item["share_pct"] = round(item.get("doc_count", 0) / total * 100, 2)
            result[name] = item
        return result

