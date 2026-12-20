from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


class Module:
    module = "low_volume_catalog"
    PARAM_KEYS = ("catalog_field", "limit", "province_field", "province_size", "size", "threshold")

    def _cache_key(self, definition: MetricDefinition) -> str:
        return "_low_volume_%s" % definition.id

    def _shared(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        cached = context.get(self._cache_key(definition))
        if cached is not None:
            return cached
        from terminator.data.es_client import create_es_client

        es = context.get("es") or create_es_client()
        params = definition.params
        body = {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": str(params.get("catalog_field", "catalog")), "size": int(params.get("size", 500))},
                    "aggs": {
                        "by_province": {
                            "terms": {"field": str(params.get("province_field", "region")), "size": int(params.get("province_size", 40))}
                        },
                        "months": {"cardinality": {"field": "month_key"}},
                    }
                },
                definition.id + "_months": {"cardinality": {"field": "month_key"}},
            },
        }
        shared = es.search(index=context["es_index"], body=body)
        context[self._cache_key(definition)] = shared
        return shared

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        # Read at execution time, through the task snapshot when present.
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        aggs = response.get("aggregations", {}) if response.get("aggregations") else self._shared(definition, context).get("aggregations", {})
        months = int(aggs.get(definition.id + "_months", {}).get("value") or 1) or 1
        threshold = float(params.get("threshold", 100))
        rows = []
        for bucket in aggs.get(definition.id, {}).get("buckets", []):
            catalog = str(bucket.get("key") or "").strip()
            if not catalog or catalog == "-":
                continue
            for sub in bucket.get("by_province", {}).get("buckets", []):
                count = sub.get("doc_count", 0)
                average = count / months
                if average < threshold:
                    rows.append({
                        "catalog": catalog,
                        "province": str(sub.get("key")),
                        "count": count,
                        "months": months,
                        "average": round(average, 1),
                    })
        rows.sort(key=lambda row: row["average"])
        return {
            "id": definition.id,
            "rows": rows[: int(params.get("limit", 200))],
            "low_count": len(rows),
            "months": months,
            "threshold": int(threshold) if threshold.is_integer() else threshold,
            "catalog_count": len({row["catalog"] for row in rows}),
            "province_count": len({row["province"] for row in rows}),
            "top_provinces": "、".join(sorted({row["province"] for row in rows})[:10]),
        }
