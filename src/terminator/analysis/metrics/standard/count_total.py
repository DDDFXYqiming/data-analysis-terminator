from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "count_total"
    PARAM_KEYS = ()

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        return {"id": definition.id, "total": response.get("hits", {}).get("total", {}).get("value", 0)}

