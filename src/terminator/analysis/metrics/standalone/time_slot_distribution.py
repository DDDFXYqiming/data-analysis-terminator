from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import label_map
from terminator.config.schema import MetricDefinition


class Module:
    module = "time_slot_distribution"
    PARAM_KEYS = (
        "unit_text",
        "afternoon_end",
        "afternoon_start",
        "base_filter",
        "day_field",
        "night_end",
        "night_start",
        "period_labels",
        "top_days",
        "weekday_field",
        "weekday_names",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        base_query = dict(context.get("query") or {"match_all": {}})
        base_filter = params.get("base_filter")
        if base_filter:
            base_query = {"bool": {"must": [base_query], "filter": [base_filter]}}
        return {
            "size": 0,
            "track_total_hits": True,
            "query": base_query,
            "aggs": {
                definition.id: {
                    "date_histogram": {
                        "field": str(params.get("day_field", "created_at")),
                        "calendar_interval": "day",
                        "format": "yyyy-MM-dd HH:mm:ss",
                        "min_doc_count": 0,
                    },
                    "aggs": {
                        "by_hour": {
                            "terms": {
                                "size": 24,
                                "script": {
                                    "lang": "painless",
                                    "source": "doc[params.field].size() == 0 ? -1 : doc[params.field].value.getHour()",
                                    "params": {"field": str(params.get("day_field", "created_at"))},
                                },
                            }
                        },
                        "by_weekday": {"terms": {"field": str(params.get("weekday_field", "weekday_name")), "size": 7}},
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        unit = definition.text_param("unit_text", default="条")
        params = definition.params
        total = response.get("hits", {}).get("total", {}).get("value", 0)
        buckets = response.get("aggregations", {}).get(definition.id, {}).get("buckets", [])
        period_labels = params.get("period_labels") or {}
        label_map_value = label_map(context, "over24_timing")
        names = list(params.get("weekday_names") or [])
        afternoon_start = int(params.get("afternoon_start", 12))
        afternoon_end = int(params.get("afternoon_end", 24))
        night_start = int(params.get("night_start", 18))
        night_end = int(params.get("night_end", 8))
        periods = [
            (str(period_labels.get("early") or "上旬"), 1, 10),
            (str(period_labels.get("middle") or "中旬"), 11, 20),
            (str(period_labels.get("late") or "下旬"), 21, 31),
        ]
        counts = {name: 0 for name, _, _ in periods}
        hour_counts = {hour: 0 for hour in range(24)}
        weekday_counts = {}
        days = []
        for bucket in buckets:
            day = str(bucket.get("key_as_string") or "")[:10]
            count = bucket.get("doc_count", 0)
            if not day or not count:
                continue
            day_num = int(day[8:10])
            for name, low, high in periods:
                if low <= day_num <= high:
                    counts[name] += count
            weekdays = {str(sub.get("key")): sub.get("doc_count", 0) for sub in bucket.get("by_weekday", {}).get("buckets", [])}
            weekday = max(weekdays, key=weekdays.get) if weekdays else ""
            weekday_counts[weekday] = weekday_counts.get(weekday, 0) + count
            for sub in bucket.get("by_hour", {}).get("buckets", []):
                hour_counts[int(sub["key"])] = hour_counts.get(int(sub["key"]), 0) + sub.get("doc_count", 0)
            days.append({"day": day, "count": count, "weekday": weekday})
        days.sort(key=lambda row: -row["count"])
        top_days = days[: int(params.get("top_days", 5))]
        friday = str(label_map_value.get("friday") or "周五")
        friday_days = sum(1 for row in top_days if row["weekday"] == friday)
        period_rows = [
            {
                "key": name,
                "count": counts[name],
                "share_pct": round(counts[name] / total * 100, 2) if total else 0,
                "range": "%d-%d日" % (low, high),
            }
            for name, low, high in periods
        ]
        afternoon = sum(value for hour, value in hour_counts.items() if afternoon_start <= hour < afternoon_end)
        night = sum(value for hour, value in hour_counts.items() if hour >= night_start or hour < night_end)
        top_hours = sorted(hour_counts.items(), key=lambda item: -item[1])[:5]
        return {
            "id": definition.id,
            "total": total,
            "days": len(days),
            "period_rows": period_rows,
            "period_top": max(period_rows, key=lambda row: row["count"])["key"] if period_rows else "",
            "top_days": top_days,
            "top_day_text": "、".join(f"%s（%s，%s{unit}）" % (row["day"], row["weekday"], format(row["count"], ",")) for row in top_days),
            "friday_days": friday_days,
            "afternoon_count": afternoon,
            "afternoon_pct": round(afternoon / total * 100, 2) if total else 0,
            "afternoon_range": "%d-%d时" % (afternoon_start, afternoon_end),
            "night_count": night,
            "night_pct": round(night / total * 100, 2) if total else 0,
            "night_range": "0-%d时、%d-24时" % (night_end, night_start),
            "hour_rows": [{"key": "%d时" % hour, "count": value} for hour, value in top_hours],
            "weekday_rows": sorted(
                [{"key": key, "count": value, "share_pct": round(value / total * 100, 2) if total else 0} for key, value in weekday_counts.items()],
                key=lambda row: names.index(row["key"]) if row["key"] in names else 99,
            ),
        }
