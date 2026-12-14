from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


def _pct(part: int, whole: int) -> float:
    return round(part / whole * 100, 2) if whole else 0.0


def _ratio(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _sorted_provinces(pairs: list[tuple[str, int]]) -> list[tuple[str, int]]:
    return sorted(pairs, key=lambda item: (-item[1], item[0]))


class Module:
    module = "category_concentration"
    PARAM_KEYS = (
        "cr_size",
        "detail_limit",
        "hhi_labels",
        "hhi_levels",
        "level1_field",
        "level1_size",
        "lq_threshold",
        "province_field",
        "province_separator",
        "province_size",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        level1_field = definition.text_param("level1_field", default="category")
        province_field = definition.text_param("province_field", default="region")
        level1_size = definition.int_param("level1_size", default=10)
        province_size = definition.int_param("province_size", default=40)
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id: {
                    "terms": {"field": level1_field, "size": level1_size},
                    "aggs": {
                        definition.id + "_inner": {
                            "terms": {"field": province_field, "size": province_size}
                        }
                    },
                },
                definition.id + "_all": {
                    "terms": {"field": province_field, "size": province_size}
                },
            },
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        inner_name = definition.id + "_inner"
        all_name = definition.id + "_all"
        separator = definition.text_param("province_separator", default="；")
        cr_size = definition.int_param("cr_size", default=3)
        detail_limit = definition.int_param("detail_limit", default=2000)
        levels = definition.map_param("hhi_levels")
        labels = definition.map_param("hhi_labels")
        low = levels.get("low")
        mid = levels.get("mid")
        lq_threshold = definition.params.get("lq_threshold")

        total = int(response.get("hits", {}).get("total", {}).get("value", 0) or 0)
        aggregations = response.get("aggregations", {}) or {}
        province_total = {
            str(bucket.get("key")): int(bucket.get("doc_count") or 0)
            for bucket in aggregations.get(all_name, {}).get("buckets", [])
        }

        def judge(hhi: float) -> str:
            if low is not None and hhi < float(low):
                return str(labels.get("low") or "")
            if mid is not None and hhi > float(mid):
                return str(labels.get("high") or "")
            return str(labels.get("mid") or "")

        def concentration(pairs: list[tuple[str, int]], base: int) -> dict[str, Any]:
            ordered = _sorted_provinces(pairs)
            if not ordered or not base:
                return {
                    "top_province": "",
                    "top_province_count": 0,
                    "top_share_pct": 0.0,
                    "cr3_provinces": "",
                    "cr3_share_pct": 0.0,
                    "hhi": 0.0,
                    "hhi_level": "",
                    "province_count": len(ordered),
                }
            head = ordered[:cr_size]
            hhi = round(sum(_ratio(count, base) ** 2 for _, count in ordered), 4)
            return {
                "top_province": ordered[0][0],
                "top_province_count": ordered[0][1],
                "top_share_pct": _pct(ordered[0][1], base),
                "cr3_provinces": separator.join(name for name, _ in head),
                "cr3_share_pct": _pct(sum(count for _, count in head), base),
                "hhi": hhi,
                "hhi_level": judge(hhi),
                "province_count": len(ordered),
            }

        rows: list[dict[str, Any]] = []
        detail_rows: list[dict[str, Any]] = []
        for bucket in aggregations.get(definition.id, {}).get("buckets", []):
            level1 = str(bucket.get("key"))
            level_total = int(bucket.get("doc_count") or 0)
            pairs = [
                (str(sub.get("key")), int(sub.get("doc_count") or 0))
                for sub in bucket.get(inner_name, {}).get("buckets", [])
            ]
            ordered = _sorted_provinces(pairs)
            row: dict[str, Any] = {
                "level1": level1,
                "count": level_total,
                "share_pct": _pct(level_total, total),
            }
            row.update(concentration(ordered, level_total))
            lq_pairs: list[tuple[str, float]] = []
            for province, count in ordered:
                share_in_level1 = _ratio(count, level_total)
                share_in_all = _ratio(province_total.get(province, 0), total)
                lq = round(share_in_level1 / share_in_all, 2) if share_in_all else 0.0
                lq_pairs.append((province, lq))
                detail_rows.append({
                    "level1": level1,
                    "province": province,
                    "count": count,
                    # 参考分支这里用的是被处理过的键名 `share_in_level1_pct`，
                    # 值对、label 是「占该分类比例」，但键名不是可读字段名。
                    # main 的 profiles 里 grep 到 0 处引用它，所以主键换成语义名
                    # `share_pct`；旧键同时保留，让从参考分支搬来的配置照样取得到列。
                    "share_pct": _pct(count, level_total),
                    "share_in_level1_pct": _pct(count, level_total),
                    "share_in_province_pct": _pct(count, province_total.get(province, 0)),
                    "lq": lq,
                })
            if lq_pairs:
                best_province, best_lq = max(lq_pairs, key=lambda item: (item[1], item[0]))
                row["lq_province"] = best_province
                row["lq_value"] = best_lq
            else:
                row["lq_province"] = ""
                row["lq_value"] = 0.0
            if lq_threshold is not None:
                above = [name for name, value in sorted(lq_pairs, key=lambda item: (-item[1], item[0]))
                         if value > float(lq_threshold)]
                row["lq_above_provinces"] = separator.join(above)
                row["lq_above_count"] = len(above)
            rows.append(row)

        rows.sort(key=lambda item: (-item["count"], item["level1"]))
        detail_rows.sort(key=lambda item: (-item["count"], item["level1"], item["province"]))
        summary = concentration(list(province_total.items()), total)
        summary["count"] = total
        return {
            "id": definition.id,
            "rows": rows,
            "detail_rows": detail_rows[:detail_limit] if detail_limit > 0 else detail_rows,
            "detail_total": len(detail_rows),
            "summary": summary,
            "total": total,
        }
