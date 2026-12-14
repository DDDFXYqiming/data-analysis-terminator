from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


class Module:
    module = "subcategory_regions"
    PARAM_KEYS = ("field", "province_field", "province_size", "size", "top_n")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = definition.text_param("field", default="subcategory")
        province_field = definition.text_param("province_field", default="region")
        size = definition.int_param("size", default=15)
        province_size = definition.int_param("province_size", default=10)
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": field, "size": size},
                    "aggs": {
                        "by_province": {"terms": {"field": province_field, "size": province_size}}
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        top_n = definition.int_param("top_n", default=3)
        rows = []
        for bucket in response.get("aggregations", {}).get(definition.id, {}).get("buckets", []):
            provinces = [
                {"province": str(sub.get("key")), "count": int(sub.get("doc_count") or 0)}
                for sub in bucket.get("by_province", {}).get("buckets", [])
            ]
            rows.append({
                "level2": str(bucket.get("key")),
                "key": str(bucket.get("key")),
                "count": int(bucket.get("doc_count") or 0),
                "province_count": len(provinces),
                "top_provinces": "、".join(item["province"] for item in provinces[:top_n]),
                "by_province": provinces,
            })
        return {
            "id": definition.id,
            "rows": rows,
            "level2_count": len(rows),
            "total": sum(row["count"] for row in rows),
        }
