from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "terms_nested"
    PARAM_KEYS = (
        "base_filter",
        "exclude",
        "field",
        "keep_blank",
        "size",
        "sub2_agg",
        "sub2_agg_name",
        "sub_agg",
        "sub_agg_name",
    )

    PARAM_SCHEMA = {
        "keep_blank": {"type": "boolean", "desc": "保留空父组"},
        "sub_agg": {"type": "object", "desc": "第一层子统计", "formOmit": "由子统计面板配置"},
        "sub2_agg": {"type": "object", "desc": "第二层子统计", "formOmit": "由子统计面板配置"},
        "sub_agg_name": {"type": "string", "desc": "第一层结果名称", "formOmit": "保留原命名与引用"},
        "sub2_agg_name": {"type": "string", "desc": "第二层结果名称", "formOmit": "保留原命名与引用"},
        "base_filter": {"type": "object", "desc": "已有附加筛选", "formOmit": "旧版高级筛选原样保留"},
    }

    def _build_agg(self, agg_config: dict, agg_name: str) -> dict:
        agg_type = agg_config.get("type")
        body = {}
        if agg_type == "filter":
            body[agg_name] = {"filter": agg_config.get("filter", {"match_all": {}})}
        elif agg_type == "terms":
            terms = {"field": agg_config.get("field", ""), "size": agg_config.get("size", 50)}
            if agg_config.get("exclude"):
                terms["exclude"] = [str(value) for value in agg_config["exclude"]]
            body[agg_name] = {"terms": terms}
        elif agg_type == "date_histogram":
            histogram = {
                "field": agg_config.get("field", "created_at"),
                "calendar_interval": agg_config.get("calendar_interval", "month"),
                "format": agg_config.get("format", "yyyy-MM"),
                "min_doc_count": int(agg_config.get("min_doc_count", 0)),
            }
            body[agg_name] = {"date_histogram": histogram}
        elif agg_type == "stats":
            body[agg_name] = {"stats": {"field": agg_config.get("field", "")}}
        elif agg_type == "percentiles":
            body[agg_name] = {
                "percentiles": {"field": agg_config.get("field", ""), "percents": agg_config.get("percents") or [50, 90, 95]}
            }
        elif agg_type == "raw" and isinstance(agg_config.get("body"), dict):
            body[agg_name] = agg_config["body"]
        return body

    def _with_exclude(self, base: dict, field: str, exclude: Any) -> dict:
        values = [str(value) for value in (exclude or [])]
        if not values:
            return base
        return {"bool": {"must": [base], "must_not": [{"terms": {field: values}}]}}

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", ""))
        size = int(definition.params.get("size", 50))
        sub_agg = definition.params.get("sub_agg", {})
        sub_agg_name = str(definition.params.get("sub_agg_name", "inner"))
        sub2_agg = definition.params.get("sub2_agg", {})
        sub2_agg_name = str(definition.params.get("sub2_agg_name", "inner2"))

        inner_aggs = self._build_agg(sub_agg, sub_agg_name)
        if sub2_agg:
            sub2_body = self._build_agg(sub2_agg, sub2_agg_name)
            inner_aggs[sub_agg_name]["aggs"] = sub2_body

        exclude = definition.params.get("exclude")
        base_query = dict(context.get("query") or {"match_all": {}})
        base_filter = definition.params.get("base_filter")
        standalone = False
        if base_filter:
            extra = base_filter.get("bool", {}).get("filter") if isinstance(base_filter, dict) else None
            extra = extra if extra else [base_filter]
            base_query = {"bool": {"must": [base_query], "filter": extra}}
            standalone = True
        plan = {
            "size": 0,
            "query": self._with_exclude(base_query, field, exclude),
            "aggs": {
                definition.id: {
                    "terms": {"field": field, "size": size},
                    "aggs": inner_aggs,
                }
            },
        }
        if exclude or standalone:
            plan["__standalone__"] = True
        return plan

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        buckets = aggs.get(definition.id, {}).get("buckets", [])
        sub_name = str(definition.params.get("sub_agg_name", "inner"))
        sub2_name = str(definition.params.get("sub2_agg_name", "inner2"))
        keep_blank = bool(definition.params.get("keep_blank"))
        items = []
        for bucket in buckets:
            if not keep_blank and str(bucket["key"]).strip() in ("", "-"):
                continue
            row: dict[str, Any] = {"key": bucket["key"], "count": bucket["doc_count"]}
            sub_buckets = (bucket.get(sub_name) or {}).get("buckets")
            if sub_buckets is not None:
                row[sub_name] = [
                    {"key": str(sub.get("key_as_string") or sub.get("key")), "count": sub["doc_count"]} for sub in sub_buckets
                ]
                for sub in sub_buckets:
                    sub_key = str(sub.get("key_as_string") or sub.get("key"))
                    row["%s_%s" % (sub_name, sub_key)] = sub["doc_count"]
                    sub2_buckets = (sub.get(sub2_name) or {}).get("buckets")
                    if sub2_buckets is not None:
                        row["%s_%s_%s" % (sub_name, sub_key, sub2_name)] = [
                            {"key": str(s2.get("key_as_string") or s2.get("key")), "count": s2["doc_count"]} for s2 in sub2_buckets
                        ]
            sub_stats = bucket.get(sub_name) or {}
            if sub_buckets is None and any(key in sub_stats for key in ("avg", "sum", "min", "max", "count")):
                row[sub_name] = {
                    "count": sub_stats.get("count"),
                    "avg": round(sub_stats.get("avg") or 0, 2),
                    "min": round(sub_stats.get("min") or 0, 2),
                    "max": round(sub_stats.get("max") or 0, 2),
                    "sum": round(sub_stats.get("sum") or 0, 2),
                }
            sub_values = (bucket.get(sub_name) or {}).get("values")
            if sub_values is not None:
                row[sub_name] = {str(key).replace(".0", ""): round(value or 0, 2) for key, value in sub_values.items()}
                for key, value in sub_values.items():
                    row["%s_p%s" % (sub_name, str(key).replace(".0", ""))] = round(value or 0, 2)
            items.append(row)
        parent_meta = aggs.get(definition.id, {})
        coverage = {k: parent_meta[k] for k in ("sum_other_doc_count", "doc_count_error_upper_bound")
                    if k in parent_meta}
        return {"id": definition.id, "buckets": buckets, "items": items, "nested_bucket_coverage": coverage}

