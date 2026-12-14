from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


class Module:
    module = "entity_scale"
    PARAM_KEYS = (
        "region_unit",
        "field",
        "month_field",
        "province_field",
        "tiers",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        grid_field = str(definition.params.get("field", "entity_id"))
        prov_field = str(definition.params.get("province_field", "region"))
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {"cardinality": {"field": grid_field, "precision_threshold": 40000}},
                "by_province": {"terms": {"field": prov_field, "size": 40}},
                "by_month": {"date_histogram": {"field": str(definition.params.get("month_field", "created_at")), "calendar_interval": "month", "format": "%Y-%m", "min_doc_count": 1}},
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        profile = context.get("data_profile") or {}
        total = response.get("hits", {}).get("total", {}).get("value", 0)
        aggs = response.get("aggregations", {})
        active_grids = aggs.get(definition.id, {}).get("value", 0)
        months = len(aggs.get("by_month", {}).get("buckets", [])) or 1
        province_staff = profile.get("province_staff") or {}
        province_grids = profile.get("province_grid_count") or {}
        province_buckets = aggs.get("by_province", {}).get("buckets", [])
        present = [str(bucket.get("key")) for bucket in province_buckets]
        staff = int(profile.get("grid_staff_count") or 0) or sum(int(province_staff.get(name) or 0) for name in present)
        total_grids = sum(int(province_grids.get(name) or 0) for name in present) or int(profile.get("total_grid_count") or 0) or None

        tiers = definition.params.get("tiers") or []
        rows = []
        for bucket in aggs.get("by_province", {}).get("buckets", []):
            name = bucket.get("key")
            count = bucket.get("doc_count", 0)
            prov_staff = province_staff.get(name) or 0
            prov_grids = province_grids.get(name) or 0
            average = count / months
            tier = ""
            for bound, label in tiers:
                if average >= int(bound):
                    tier = str(label)
                    break
            rows.append({
                "key": name,
                "count": count,
                "tier": tier or (str(tiers[-1][1]) if tiers else ""),
                "share_pct": round(count / total * 100, 2) if total else 0.0,
                "staff": prov_staff,
                "average": round(average, 2),
                "per_capita": ("%.3f" % (average / prov_staff)) if prov_staff else None,
                "grids": prov_grids,
                "grid_share_pct": round(prov_grids / total_grids * 100, 2) if total_grids and prov_grids else None,
            })
        tier_rows: dict[str, dict[str, Any]] = {}
        for row in rows:
            tier = str(row.get("tier") or "")
            if not tier:
                continue
            bucket = tier_rows.setdefault(tier, {"tier": tier, "province_count": 0, "count": 0})
            bucket["province_count"] += 1
            bucket["count"] += int(row.get("count") or 0)
        tier_order = [str(label) for _, label in tiers]
        tier_summary = sorted(tier_rows.values(), key=lambda item: tier_order.index(item["tier"]) if item["tier"] in tier_order else 99)
        return {
            "id": definition.id,
            "tier_rows": tier_summary,
            "tier_text": "、".join("%s %d%s" % (row["tier"], row["province_count"], definition.text_param("region_unit", default="个区域")) for row in tier_summary),
            "total": total,
            "active_grids": active_grids,
            "total_grids": total_grids,
            "grid_coverage_pct": round(active_grids / total_grids * 100, 2) if total_grids else None,
            "grid_staff_count": staff,
            "month_count": months,
            "per_capita": ("%.3f" % (total / months / staff)) if staff else None,
            "per_capita_missing": not staff,
            "coverage_missing": not total_grids,
            "rows": rows,
        }
