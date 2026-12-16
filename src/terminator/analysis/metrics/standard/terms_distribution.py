from __future__ import annotations
from typing import Any
from terminator.config.schema import MetricDefinition


class Module:
    module = "terms_distribution"
    PARAM_KEYS = (
        "anomaly_flag",
        "base_filter",
        "exclude",
        "field",
        "size",
        "top3_share_pct",
    )

    PARAM_SCHEMA = {
        "base_filter": {
            "type": "object", "desc": "额外 ES 过滤条件",
            "formOmit": "留空沿用方案统计范围；额外过滤条件用对话配置",
        },
    }

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", ""))
        size = int(definition.params.get("size", 50))
        exclude = [str(value) for value in definition.params.get("exclude", [])]
        base = dict(context.get("query") or {"match_all": {}})
        extra = definition.params.get("base_filter")
        if isinstance(extra, dict):
            base = {"bool": {"must": [base, extra]}}
        query = {"bool": {"must": [base], "must_not": [{"terms": {field: exclude}}]}} if exclude else base
        plan = {
            "size": 0,
            "track_total_hits": True,
            "query": query,
            "aggs": {definition.id: {"terms": {"field": field, "size": size}}},
        }
        if exclude or isinstance(extra, dict):
            plan["__standalone__"] = True
        return plan

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        aggs = response.get("aggregations", {})
        buckets = aggs.get(definition.id, {}).get("buckets", [])
        total = response.get("hits", {}).get("total", {})
        total = total.get("value") if isinstance(total, dict) else total
        items = [{"key": b["key"], "count": b["doc_count"]} for b in buckets]
        if total:
            for item in items:
                item["share_pct"] = round(item["count"] / total * 100, 2)
        result = {"id": definition.id, "buckets": buckets, "items": items, "total": total}
        if context.get("preview_metric_id") == definition.id:
            agg = aggs.get(definition.id, {})
            result["_preview_coverage"] = {
                "other": agg.get("sum_other_doc_count"),
                "error": agg.get("doc_count_error_upper_bound"),
            }
        anomaly_flag = definition.params.get("anomaly_flag")
        if anomaly_flag is not None:
            high = float((anomaly_flag or {}).get("high_share", 90) if isinstance(anomaly_flag, dict) else 90)
            rows = []
            for item in items:
                share = item.get("share_pct", 0.0)
                if share > high:
                    flag = "占比超过%s%%" % high
                elif item["count"] == 0:
                    flag = (anomaly_flag or {}).get("zero_label", "无记录") if isinstance(anomaly_flag, dict) else "无记录"
                else:
                    flag = "正常"
                rows.append({"key": item["key"], "count": item["count"], "share_pct": share, "anomaly": flag})
            result["rows"] = rows
            result["high_share"] = high
            result["anomaly_count"] = sum(1 for row in rows if row["anomaly"] != "正常")
            if definition.params.get("top3_share_pct"):
                top3 = sum(row["count"] for row in rows[:3])
                result["top3_share_pct"] = round(top3 / total * 100, 2) if total else 0.0
        return result

