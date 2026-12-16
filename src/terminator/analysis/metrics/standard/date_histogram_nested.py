from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "date_histogram_nested"
    PARAM_KEYS = (
        "calendar_interval",
        "field",
        "sub_agg",
        "sub_agg_name",
    )

    PARAM_SCHEMA = {
        "field": {"type": "string", "desc": "日期字段", "required": True},
        "calendar_interval": {
            "type": "enum", "desc": "时间间隔", "default": "day",
            "options": ["day", "week", "month", "quarter", "year"],
        },
        "sub_agg": {
            "type": "object", "desc": "子聚合配置", "formOmitChangesShape": True,
            "formOmit": "不配置子聚合，只按时间统计，不返回每个时间段内的分类分组",
        },
        "sub_agg_name": {
            "type": "string", "desc": "子聚合结果键", "formOmit": "仅在配置子聚合时生效",
        },
    }

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", "timestamp"))
        interval = str(definition.params.get("calendar_interval", "day"))
        sub_agg = definition.params.get("sub_agg", {})
        sub_agg_name = str(definition.params.get("sub_agg_name", "inner"))

        sub_agg_body = {}
        if sub_agg.get("type") == "terms":
            sub_agg_body[sub_agg_name] = {"terms": {"field": sub_agg["field"], "size": sub_agg.get("size", 20)}}

        return {
            "size": 0,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "date_histogram": {"field": field, "calendar_interval": interval, "format": "yyyy-MM-dd"},
                    "aggs": sub_agg_body,
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        buckets = aggs.get(definition.id, {}).get("buckets", [])
        items = [{"key": b.get("key_as_string", b["key"]), "count": b["doc_count"]} for b in buckets]
        return {"id": definition.id, "buckets": buckets, "items": items}

