from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import province_names
from terminator.config.schema import MetricDefinition


class Module:
    module = "region_month"
    PARAM_KEYS = ("unit_text", "category_field", "field", "inner_size", "outer_size", "province_field", "province_top")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        outer = str(params.get("category_field", "category"))
        province = str(params.get("province_field", "region"))
        month = str(params.get("field", "created_at"))
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id + "_month": {
                    "date_histogram": {"field": month, "calendar_interval": "month", "format": "yyyy-MM"},
                    "aggs": {
                        definition.id: {
                            "terms": {"field": outer, "size": int(params.get("outer_size", 10))},
                            "aggs": {
                                definition.id + "_province": {
                                    "terms": {"field": province, "size": int(params.get("inner_size", 40))}
                                }
                            },
                        }
                    },
                },
                definition.id + "_province": {
                    "terms": {"field": province, "size": int(params.get("inner_size", 40))}
                },
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        unit = definition.text_param("unit_text", default="条")
        params = definition.params
        aggs = response.get("aggregations", {})
        months = aggs.get(definition.id + "_month", {}).get("buckets", [])
        latest = str(context.get("target_month") or (context.get("data_profile") or {}).get("target_month") or "")
        focus = "%s-%s" % (latest[:4], latest[4:]) if len(latest) == 6 and latest.isdigit() else ""
        if not focus and months:
            focus = str(months[-1].get("key_as_string") or "")[:7]
        buckets = []
        for month in months:
            if str(month.get("key_as_string") or "")[:7] == focus:
                buckets = month.get(definition.id, {}).get("buckets", [])
                break
        if not buckets and months:
            buckets = months[-1].get(definition.id, {}).get("buckets", [])
            focus = str(months[-1].get("key_as_string") or "")[:7]
        province_top = int(params.get("province_top", 5))
        rows: list[dict[str, Any]] = []
        matrix_rows: list[dict[str, Any]] = []
        province_totals: dict[str, int] = {}
        for bucket in buckets:
            category = str(bucket.get("key"))
            count = int(bucket.get("doc_count") or 0)
            sub_buckets = bucket.get(definition.id + "_province", {}).get("buckets", [])
            sub_rows = []
            for sub in sub_buckets:
                name = str(sub.get("key"))
                sub_count = int(sub.get("doc_count") or 0)
                share = round(sub_count / count * 100, 2) if count else 0
                sub_rows.append({"province": name, "count": sub_count, "share_pct": share})
                matrix_rows.append({"outer": category, "inner": name, "count": sub_count})
                province_totals[name] = province_totals.get(name, 0) + sub_count
            top = sub_rows[:province_top]
            top3_count = sum(row["count"] for row in sub_rows[:3])
            rows.append({
                "key": category,
                "category": category,
                "count": count,
                "province_count": len(sub_rows),
                "top_province": top[0]["province"] if top else "",
                "top_province_count": top[0]["count"] if top else 0,
                "top_share_pct": top[0]["share_pct"] if top else 0,
                "top3_share_pct": round(top3_count / count * 100, 2) if count else 0,
                "provinces": "；".join(f"%s%s{unit}（%.2f%%）" % (row["province"], "{:,}".format(row["count"]), row["share_pct"]) for row in top),
                "sub_rows": sub_rows,
            })
        rows.sort(key=lambda row: -row["count"])
        zero_rows: list[dict[str, Any]] = []
        present = {row["inner"] for row in matrix_rows}
        for province in province_names(context):
            if province not in present:
                zero_rows.append({"outer": "全部", "inner": province, "count": 0})
        total = sum(row["count"] for row in rows)
        for row in rows:
            row["share_pct"] = round(row["count"] / total * 100, 2) if total else 0
        top_province = sorted(province_totals.items(), key=lambda item: -item[1])[:5]
        return {
            "id": definition.id,
            "rows": rows,
            "matrix_rows": matrix_rows,
            "zero_rows": zero_rows,
            "month": focus,
            "total": total,
            "province_count": len(present),
            "top_province": top_province[0][0] if top_province else "",
            "top_province_count": top_province[0][1] if top_province else 0,
            "top_provinces": "、".join(f"%s%s{unit}" % (name, "{:,}".format(count)) for name, count in top_province),
        }
