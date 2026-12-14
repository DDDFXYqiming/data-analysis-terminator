from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


def _pct(count: int, previous: int) -> float | None:
    return round((count - previous) / previous * 100, 2) if previous else None


class Module:
    module = "subcategory_series"
    PARAM_KEYS = ("calendar_interval", "field", "group_field", "group_size")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = definition.text_param("field", default="created_at")
        group_field = definition.text_param("group_field", default="category")
        interval = definition.text_param("calendar_interval", default="month")
        group_size = definition.int_param("group_size", default=20)
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "date_histogram": {"field": field, "calendar_interval": interval, "format": "yyyy-MM"},
                    "aggs": {
                        definition.id + "_group": {"terms": {"field": group_field, "size": group_size}}
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        buckets = response.get("aggregations", {}).get(definition.id, {}).get("buckets", [])
        name = definition.id + "_group"
        series_rows = []
        for bucket in buckets:
            month = str(bucket.get("key_as_string") or "")[:7]
            for sub in bucket.get(name, {}).get("buckets", []):
                series_rows.append({
                    "month": month,
                    "group": str(sub.get("key")),
                    "count": int(sub.get("doc_count") or 0),
                })
        by_group: dict[str, list[dict[str, Any]]] = {}
        for row in series_rows:
            by_group.setdefault(row["group"], []).append(row)
        mom_rows = []
        for group, rows in by_group.items():
            rows.sort(key=lambda row: row["month"])
            for index, row in enumerate(rows):
                previous = rows[index - 1]["count"] if index else 0
                mom_rows.append({
                    "group": group,
                    "month": row["month"],
                    "count": row["count"],
                    "prev_count": previous,
                    "mom_pct": _pct(row["count"], previous),
                })
        comparable = [row for row in mom_rows if row["mom_pct"] is not None]
        months = sorted({row["month"] for row in series_rows})
        return {
            "id": definition.id,
            "series_rows": series_rows,
            "mom_rows": mom_rows,
            "top_rise": max(comparable, key=lambda row: row["mom_pct"]) if comparable else {},
            "top_fall": min(comparable, key=lambda row: row["mom_pct"]) if comparable else {},
            "latest_month": months[-1] if months else "",
            "month_count": len(months),
        }
