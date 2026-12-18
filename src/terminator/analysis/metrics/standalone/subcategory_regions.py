from __future__ import annotations

from hashlib import sha256
import json
from typing import Any

from terminator.config.schema import MetricDefinition


def scope_proof(definition, body, context, index):
    module = definition.module
    field = definition.text_param("group_field" if module == "trend_stats" else "field",
                                  default="subcategory" if module == "subcategory_regions" else "")
    parent = definition.text_param("parent_field") if module == "subcategory_regions" else ""
    query = body.get("query") or {"match_all": {}}
    digest = sha256(json.dumps([index, query], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    month = context.get("target_month") if definition.params.get("scope") != "all" else None
    return dict(signature=digest, field=field, parent=parent, module=module, month=month)


class Module:
    module = "subcategory_regions"
    PARAM_KEYS = ("field", "parent_field", "province_field", "province_size", "size", "top_n", "base_filter")
    PARAM_SCHEMA = {
        "field": {"type": "string", "required": True, "fieldType": "not_datetime", "desc": "分类字段"},
        "parent_field": {"type": "string", "fieldType": "not_datetime",
                         "desc": "上级分类字段（重名子分类须区分时选择）"},
        "province_field": {"type": "string", "required": True, "fieldType": "not_datetime", "desc": "省份或地区字段"},
        "province_size": {"type": "integer", "default": 10, "desc": "每类保留的地区候选数（不是表格显示条数）"},
        "size": {"type": "integer", "default": 50, "desc": "保留的分类组数（须覆盖报告中的分类）"},
        "top_n": {"type": "integer", "default": 3, "desc": "指标直接返回的主要地区数"},
        "base_filter": {
            "type": "object", "desc": "额外 Elasticsearch 过滤",
            "formOmitChangesShape": True,
            "formOmit": "表单新建沿用方案统计范围，不支持带行级限制的方案；如需额外过滤，请在配置中指定。",
        },
    }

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
