from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import label_items
from terminator.config.schema import MetricDefinition


def _pct(count: int, total: int) -> float:
    return round(count / total * 100, 2) if total else 0.0


def excluded_values(definition: MetricDefinition, context: dict[str, Any], hit_field: str) -> list[str]:
    exclude = definition.param("exclude")
    if exclude is None:
        profile = context.get("data_profile") or {}
        if hit_field == profile.get("topic_field", "topic"):
            exclude = profile.get("theme_fallbacks") or label_items(context, "theme_fallbacks")
        else:
            exclude = []
    if isinstance(exclude, (list, tuple)):
        exclude = [str(item) for item in exclude]
    else:
        exclude = [str(exclude)] if exclude else []
    return exclude


class Module:
    module = "filtered_share"
    PARAM_KEYS = ("exclude", "field", "hit_field", "size")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = definition.text_param("field", default="topic")
        hit_field = definition.text_param("hit_field", default="topic")
        size = definition.int_param("size", default=50)
        exclude = excluded_values(definition, context, hit_field)
        terms: dict[str, Any] = {"field": field, "size": size}
        if exclude:
            terms["exclude"] = exclude
        hit: dict[str, Any] = {"exists": {"field": hit_field}}
        if exclude:
            hit = {
                "bool": {
                    "filter": [{"exists": {"field": hit_field}}],
                    "must_not": [{"terms": {hit_field: exclude}}],
                }
            }
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {"terms": terms},
                definition.id + "_hit": {"filter": hit},
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        total = int(((response.get("hits") or {}).get("total") or {}).get("value") or 0)
        aggs = response.get("aggregations") or {}
        hit_total = int((aggs.get(definition.id + "_hit") or {}).get("doc_count") or 0)
        rows = []
        for bucket in (aggs.get(definition.id) or {}).get("buckets", []):
            count = int(bucket.get("doc_count") or 0)
            rows.append({
                "key": str(bucket.get("key")),
                "count": count,
                "share_all_pct": _pct(count, total),
                "share_hit_pct": _pct(count, hit_total),
            })
        return {
            "id": definition.id,
            "rows": rows,
            "total": total,
            "hit_total": hit_total,
            "hit_share_pct": _pct(hit_total, total),
        }
