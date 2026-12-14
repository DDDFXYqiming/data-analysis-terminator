from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


class Module:
    module = "region_catalog"
    PARAM_KEYS = (
        "catalog_field",
        "province_field",
        "size",
        "catalog_high",
        "catalog_low",
        "high_label",
        "low_label",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        prov_field = str(definition.params.get("province_field", "region"))
        catalog_field = str(definition.params.get("catalog_field", "catalog"))
        size = int(definition.params.get("size", 40))
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": prov_field, "size": size},
                    "aggs": {"catalog": {"cardinality": {"field": catalog_field, "precision_threshold": 40000}}},
                }
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        total = response.get("hits", {}).get("total", {}).get("value", 0)
        buckets = response.get("aggregations", {}).get(definition.id, {}).get("buckets", [])
        rows = [
            {
                "key": bucket.get("key"),
                "count": bucket.get("doc_count", 0),
                "catalog_count": bucket.get("catalog", {}).get("value", 0),
                "share_pct": round(bucket.get("doc_count", 0) / total * 100, 2) if total else 0.0,
            }
            for bucket in buckets
        ]
        rows.sort(key=lambda row: -int(row.get("catalog_count") or 0))
        catalogs = [int(row["catalog_count"]) for row in rows]
        average = sum(catalogs) / len(catalogs) if catalogs else 0.0
        high = definition.float_param("catalog_high", default=0)
        low = definition.float_param("catalog_low", default=0)
        high_label = definition.text_param("high_label", default="过多")
        low_label = definition.text_param("low_label", default="过少")
        high_rows = []
        low_rows = []
        for row in rows:
            catalog = int(row.get("catalog_count") or 0)
            row["diff_vs_avg"] = round(catalog - average, 1)
            if high and catalog > high:
                row["catalog_flag"] = high_label
                high_rows.append(row)
            elif low and catalog < low:
                row["catalog_flag"] = low_label
                low_rows.append(row)
            elif average and catalog < average * 0.5:
                row["catalog_flag"] = "偏少"
            elif average and catalog > average * 1.5:
                row["catalog_flag"] = "偏多"
            else:
                row["catalog_flag"] = ""
        return {
            "id": definition.id,
            "rows": rows,
            "total": total,
            "province_count": len(rows),
            "max_catalog": max(catalogs) if catalogs else 0,
            "min_catalog": min(catalogs) if catalogs else 0,
            "average_catalog": round(sum(catalogs) / len(catalogs), 1) if catalogs else 0,
            "high_rows": high_rows,
            "low_rows": low_rows,
            "high_count": len(high_rows),
            "low_count": len(low_rows),
            "high_provinces": "、".join(str(row["key"]) for row in high_rows),
            "low_provinces": "、".join(str(row["key"]) for row in low_rows),
        }
