from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import label_items
from terminator.config.schema import MetricDefinition


def _pct(count: int, total: int) -> float:
    return round(count / total * 100, 2) if total else 0.0


def _example(bucket: dict[str, Any], field: str, limit: int) -> str:
    if not field:
        return ""
    hits = ((bucket.get("docs") or {}).get("hits") or {}).get("hits") or []
    for hit in hits:
        value = (hit.get("_source") or {}).get(field)
        if value:
            return " ".join(str(value).split())[:limit]
    return ""


def _excluded(definition: MetricDefinition, context: dict[str, Any]) -> list[str]:
    raw = definition.param("exclude")
    if raw is None:
        profile = context.get("data_profile") or {}
        raw = profile.get("theme_fallbacks") or label_items(context, "theme_fallbacks")
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    return [str(raw)] if raw else []


class Module:
    module = "group_share"
    PARAM_SCHEMA = {
        "example_field": {"type": "string", "desc": "可选示例的原始字段"},
        "example_limit": {"type": "integer", "desc": "每条示例的最大字符数"},
        "inner_size": {"type": "integer", "desc": "每组检索的主题数上限"},
        "level1_field": {"type": "string", "desc": "一级分组字段", "fieldType": "not_datetime"},
        "outer_size": {"type": "integer", "desc": "检索的一级分组数上限"},
        "theme_field": {"type": "string", "desc": "组内主题字段", "fieldType": "not_datetime"},
        "top_share_n": {"type": "integer", "desc": "计算头部主题合计占比的数量"},
    }
    PARAM_KEYS = (
        "unit_text",
        "example_field",
        "example_limit",
        "exclude",
        "inner_size",
        "level1_field",
        "outer_size",
        "theme_field",
        "top_n",
        "top_share_n",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        level1_field = definition.text_param("level1_field", default="category")
        theme_field = definition.text_param("theme_field", default="topic")
        example_field = definition.text_param("example_field", default="content")
        inner_aggs: dict[str, Any] = {}
        if example_field:
            inner_aggs["docs"] = {"top_hits": {"size": 1, "_source": {"includes": [example_field]}}}
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": level1_field, "size": definition.int_param("outer_size", default=20)},
                    "aggs": {
                        definition.id + "_inner": {
                            "terms": {"field": theme_field, "size": definition.int_param("inner_size", default=100)},
                            "aggs": inner_aggs,
                        }
                    },
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        unit = definition.text_param("unit_text", default="条")
        total = int(((response.get("hits") or {}).get("total") or {}).get("value") or 0)
        buckets = ((response.get("aggregations") or {}).get(definition.id) or {}).get("buckets", [])
        inner_name = definition.id + "_inner"
        example_field = definition.text_param("example_field", default="content")
        example_limit = definition.int_param("example_limit", default=60)
        top_n = definition.int_param("top_n", default=3)
        top_share_n = definition.int_param("top_share_n", default=3)
        excluded = set(_excluded(definition, context))
        rows: list[dict[str, Any]] = []
        fallback_rows: list[dict[str, Any]] = []
        group_rows: list[dict[str, Any]] = []
        for bucket in sorted(buckets, key=lambda item: -int(item.get("doc_count") or 0)):
            level1 = str(bucket.get("key"))
            group_count = int(bucket.get("doc_count") or 0)
            ranked = sorted(
                (bucket.get(inner_name) or {}).get("buckets", []),
                key=lambda item: -int(item.get("doc_count") or 0),
            )
            kept = [item for item in ranked if str(item.get("key")) not in excluded]
            dropped = [item for item in ranked if str(item.get("key")) in excluded]
            covered = sum(int(item.get("doc_count") or 0) for item in kept)
            dropped_count = sum(int(item.get("doc_count") or 0) for item in dropped)
            leading = kept[:top_share_n]
            leading_count = sum(int(item.get("doc_count") or 0) for item in leading)
            for rank, item in enumerate(kept[:top_n], start=1):
                count = int(item.get("doc_count") or 0)
                rows.append({
                    "level1": level1,
                    "theme": str(item.get("key")),
                    "count": count,
                    "share_in_group_pct": _pct(count, group_count),
                    "share_in_covered_pct": _pct(count, covered),
                    "share_all_pct": _pct(count, total),
                    "rank_in_group": rank,
                    "group_count": group_count,
                    "example": _example(item, example_field, example_limit),
                })
            for rank, item in enumerate(dropped, start=1):
                count = int(item.get("doc_count") or 0)
                fallback_rows.append({
                    "level1": level1,
                    "theme": str(item.get("key")),
                    "count": count,
                    "share_in_group_pct": _pct(count, group_count),
                    "share_all_pct": _pct(count, total),
                    "rank_in_group": rank,
                    "group_count": group_count,
                    "example": _example(item, example_field, example_limit),
                })
            group_rows.append({
                "level1": level1,
                "count": group_count,
                "share_all_pct": _pct(group_count, total),
                "top3_share_pct": _pct(leading_count, group_count),
                "top3_covered_pct": _pct(leading_count, covered),
                "top3_labels": "；".join(
                    f"%s %s{unit}" % (str(item.get("key")), "{:,}".format(int(item.get("doc_count") or 0)))
                    for item in leading
                ),
                "theme_count": len(kept),
                "covered_count": covered,
                "covered_share_pct": _pct(covered, group_count),
                "fallback_count": dropped_count,
                "fallback_share_pct": _pct(dropped_count, group_count),
            })
        return {
            "id": definition.id,
            "rows": rows,
            "group_rows": group_rows,
            "fallback_rows": fallback_rows,
            "group_count": len(group_rows),
            "excluded": sorted(excluded),
            "total": total,
        }
