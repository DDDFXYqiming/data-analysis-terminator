from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


class Module:
    module = "period_quality"
    PARAM_KEYS = (
        "calendar_interval",
        "field",
        "format",
        "hours_field",
        "labels",
        "satisf_field",
        "satisf_filter",
        "solve_field",
        "timely_field",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        prefix = definition.id
        satisf_stats = {"stats": {"field": str(params.get("satisf_field", "score"))}}
        satisf_filter = params.get("satisf_filter")
        if satisf_filter:
            satisf_agg = {"filter": satisf_filter, "aggs": {prefix + "_satisf_stats": satisf_stats}}
        else:
            satisf_agg = satisf_stats
        aggs: dict[str, Any] = {
            prefix + "_hours": {"stats": {"field": str(params.get("hours_field", "duration_hours"))}},
            prefix + "_satisf": satisf_agg,
        }
        for name, field_key in (("timely", "timely_field"), ("solve", "solve_field")):
            field = str(params.get(field_key) or "")
            if not field:
                continue
            aggs[prefix + "_" + name] = {"terms": {"field": field, "size": 10}}
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                prefix: {
                    "date_histogram": {
                        "field": str(params.get("field", "created_at")),
                        "calendar_interval": str(params.get("calendar_interval", "quarter")),
                        "format": str(params.get("format", "yyyy-Q")),
                        "min_doc_count": 1,
                    },
                    "aggs": aggs,
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        labels = definition.map_param("labels")
        prefix = definition.id
        rows = []
        for bucket in response.get("aggregations", {}).get(prefix, {}).get("buckets", []):
            count = bucket.get("doc_count", 0)
            hours = bucket.get(prefix + "_hours") or {}
            satisf = bucket.get(prefix + "_satisf") or {}
            if satisf.get(prefix + "_satisf_stats") is not None:
                satisf = satisf.get(prefix + "_satisf_stats") or {}
            row = {
                "period": str(bucket.get("key_as_string", "")),
                "count": count,
                "avg_hours": round(float(hours.get("avg") or 0), 2) if hours.get("count") else None,
                "avg_satisf": round(float(satisf.get("avg") or 0), 2) if satisf.get("count") else None,
                "satisf_count": satisf.get("count", 0),
            }
            for name in ("timely", "solve"):
                buckets = bucket.get(prefix + "_" + name, {}).get("buckets", [])
                counts = {str(item.get("key")): item.get("doc_count", 0) for item in buckets}
                pair = labels.get(name) or ["", ""]
                hit = counts.get(str(pair[0]), 0)
                miss = counts.get(str(pair[1]), 0)
                row[name + "_count"] = hit
                row[name + "_miss"] = miss
                row[name + "_rate"] = round(hit / (hit + miss) * 100, 2) if (hit + miss) else None
            rows.append(row)
        return {"id": definition.id, "rows": rows, "total": sum(row["count"] for row in rows)}
