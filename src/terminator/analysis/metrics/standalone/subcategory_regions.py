from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


class Module:
    module = "subcategory_regions"
    PARAM_KEYS = ("field", "parent_field", "province_field", "province_size", "size", "top_n", "base_filter")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = definition.text_param("field", default="subcategory")
        province_field = definition.text_param("province_field", default="region")
        size = definition.int_param("size", default=15)
        top_n = max(1, definition.int_param("top_n", default=3))
        province_size = max(top_n, definition.int_param("province_size", default=10))
        parent = definition.text_param("parent_field")
        grouping = {"multi_terms": {"terms": [{"field": parent}, {"field": field}], "size": size}} if parent else {
            "terms": {"field": field, "size": size}
        }
        query = dict(context.get("query") or {"match_all": {}})
        if isinstance(extra := definition.params.get("base_filter"), dict):
            query = {"bool": {"must": [query, extra]}}
        return {
            "size": 0,
            "track_total_hits": True,
            "query": query,
            "aggs": {
                definition.id: {
                    **grouping,
                    "aggs": {
                        "by_province": {"terms": {"field": province_field, "size": province_size}}
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        top_n = max(1, definition.int_param("top_n", default=3))
        parent = definition.text_param("parent_field")
        rows = []
        for bucket in response.get("aggregations", {}).get(definition.id, {}).get("buckets", []):
            provinces = [
                {"province": str(sub.get("key")), "count": int(sub.get("doc_count") or 0)}
                for sub in bucket.get("by_province", {}).get("buckets", [])
            ]
            key = bucket.get("key")
            if parent:
                level1, level2 = map(str, key)
                keys = {"level1": level1, "level2": level2, "key": level2}
            else:
                keys = {"level2": str(key), "key": str(key)}
            rows.append({
                **keys,
                "count": int(bucket.get("doc_count") or 0),
                "province_count": len(provinces),
                "top_provinces": "、".join(item["province"] for item in provinces[:top_n]),
                "by_province": provinces,
                "province_uncertain": bool((bucket.get("by_province") or {}).get("doc_count_error_upper_bound", 0)),
            })
        return {
            "id": definition.id,
            "rows": rows,
            "level2_count": len(rows),
            "total": sum(row["count"] for row in rows),
            "_province_capacity": max(top_n, definition.int_param("province_size", default=10)),
        }
