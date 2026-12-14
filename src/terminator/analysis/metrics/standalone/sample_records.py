from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


class Module:
    module = "sample_records"
    PARAM_KEYS = (
        "fields",
        "filters",
        "size",
        "sort",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        fields = [str(name) for name in (params.get("fields") or [])]
        query = dict(context.get("query") or {"match_all": {}})
        filters = params.get("filters") or []
        if filters:
            query = {"bool": {"must": [query], "filter": filters}}
        return {
            "__standalone__": True,
            "size": int(params.get("size", 50)),
            "track_total_hits": True,
            "query": query,
            "_source": fields,
            "sort": params.get("sort") or [{"created_at": {"order": "desc"}}],
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        total = response.get("hits", {}).get("total", {}).get("value", 0)
        hits = response.get("hits", {}).get("hits", [])
        rows = []
        for hit in hits:
            source = hit.get("_source") or {}
            rows.append({str(key): source.get(key) for key in (params.get("fields") or [])})
        return {
            "id": definition.id,
            "rows": rows,
            "total": total,
            "shown": len(rows),
            "has_more": total > len(rows),
        }
