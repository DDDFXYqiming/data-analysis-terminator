from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


class Module:
    module = "group_quality"
    PARAM_KEYS = (
        "bad_rate",
        "hours_field",
        "inner_field",
        "inner_size",
        "labels",
        "outer_field",
        "outer_size",
        "solve_field",
        "timely_field",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        prefix = definition.id
        inner_aggs: dict[str, Any] = {
            prefix + "_hours": {"stats": {"field": str(params.get("hours_field", "duration_hours"))}},
        }
        for name, key in (("timely", "timely_field"), ("solve", "solve_field")):
            field = str(params.get(key) or "")
            if field:
                inner_aggs[prefix + "_" + name] = {"terms": {"field": field, "size": 5}}
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                prefix: {
                    "terms": {
                        "field": str(params.get("outer_field", "region")),
                        "size": int(params.get("outer_size", 40)),
                    },
                    "aggs": {
                        "inner": {
                            "terms": {
                                "field": str(params.get("inner_field", "category")),
                                "size": int(params.get("inner_size", 20)),
                            },
                            "aggs": inner_aggs,
                        }
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        prefix = definition.id
        labels = definition.map_param("labels")
        bad_rate = float(params.get("bad_rate", 95))
        rows = []
        for outer in response.get("aggregations", {}).get(prefix, {}).get("buckets", []):
            for inner in outer.get("inner", {}).get("buckets", []):
                hours = inner.get(prefix + "_hours") or {}
                row = {
                    "outer": str(outer.get("key")),
                    "inner": str(inner.get("key")),
                    "count": inner.get("doc_count", 0),
                    "avg_hours": round(float(hours.get("avg") or 0), 2) if hours.get("count") else None,
                }
                for name in ("timely", "solve"):
                    counts = {str(item.get("key")): item.get("doc_count", 0)
                              for item in inner.get(prefix + "_" + name, {}).get("buckets", [])}
                    pair = labels.get(name) or ["", ""]
                    hit = counts.get(str(pair[0]), 0)
                    miss = counts.get(str(pair[1]), 0)
                    row[name + "_rate"] = round(hit / (hit + miss) * 100, 2) if (hit + miss) else None
                rate = row["timely_rate"]
                row["flag"] = "及时率偏低" if rate is not None and rate < bad_rate else "正常"
                rows.append(row)
        rows.sort(key=lambda row: -row["count"])
        return {"id": definition.id, "rows": rows, "bad_count": sum(1 for row in rows if row["flag"] != "正常")}
