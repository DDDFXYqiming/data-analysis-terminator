from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


def _key(bucket: dict[str, Any]) -> str:
    return str(bucket.get("key_as_string") or bucket.get("key") or "")


def _pct(part: int, whole: int, digits: int = 2) -> float:
    return round(part / whole * 100, digits) if whole else 0.0


class Module:
    module = "multidimensional_breakdown"
    PARAM_KEYS = (
        "calendar_interval",
        "category_field",
        "category_size",
        "detail_limit",
        "item_sep",
        "lead_sep",
        "month_field",
        "month_format",
        "month_min_doc_count",
        "month_mode",
        "month_size",
        "month_sep",
        "province_field",
        "province_size",
        "slot_field",
        "slot_order",
        "slot_sep",
        "slot_size",
        "text_pct_digits",
        "top_province_n",
        "unit_text",
    )

    def _terms(self, field: str, size: int) -> dict[str, Any]:
        return {"terms": {"field": field, "size": size}}

    def _month_agg(self, params: dict[str, Any]) -> dict[str, Any]:
        if str(params.get("month_mode", "date_histogram")) == "terms":
            return self._terms(str(params.get("month_field", "month_key")), int(params.get("month_size", 36)))
        return {
            "date_histogram": {
                "field": str(params.get("month_field", "created_at")),
                "calendar_interval": str(params.get("calendar_interval", "month")),
                "format": str(params.get("month_format", "yyyy-MM")),
                "min_doc_count": int(params.get("month_min_doc_count", 1)),
            }
        }

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        category_field = str(params.get("category_field", "category"))
        province_field = str(params.get("province_field", "region"))
        slot_field = str(params.get("slot_field", "time_slot"))
        slot_size = int(params.get("slot_size", 10))
        month_agg = self._month_agg(params)
        month_agg["aggs"] = {definition.id + "_slot4": self._terms(slot_field, slot_size)}
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {
                definition.id + "_slot_all": self._terms(slot_field, slot_size),
                definition.id: {
                    "terms": {
                        "field": category_field,
                        "size": int(params.get("category_size", 10)),
                    },
                    "aggs": {
                        definition.id + "_slot": self._terms(slot_field, slot_size),
                        definition.id + "_prov": {
                            "terms": {
                                "field": province_field,
                                "size": int(params.get("province_size", 40)),
                            },
                            "aggs": {definition.id + "_month": month_agg},
                        },
                    },
                },
            },
        }

    def _ordered(self, counter: dict[str, int], order: list[str]) -> list[tuple[str, int]]:
        if order:
            items = [(name, counter.get(name, 0)) for name in order]
            items.extend((name, value) for name, value in counter.items() if name not in order)
            return items
        return sorted(counter.items(), key=lambda item: (-item[1], item[0]))

    def _peak(self, counter: dict[str, int]) -> tuple[str, int]:
        items = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
        return items[0] if items else ("", 0)

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        top_n = int(params.get("top_province_n", 3))
        detail_limit = int(params.get("detail_limit", 5000))
        digits = int(params.get("text_pct_digits", 1))
        unit = str(params.get("unit_text", "条"))
        item_sep = str(params.get("item_sep", "；"))
        slot_sep = str(params.get("slot_sep", "；"))
        lead_sep = str(params.get("lead_sep", "·"))
        month_sep = str(params.get("month_sep", " "))
        order = [str(value) for value in (params.get("slot_order") or [])]

        raw_total = response.get("hits", {}).get("total", 0)
        total = int(raw_total.get("value", 0) if isinstance(raw_total, dict) else raw_total or 0)
        aggs = response.get("aggregations") or {}

        slot_totals: dict[str, int] = {}
        for bucket in (aggs.get(definition.id + "_slot_all") or {}).get("buckets", []):
            slot_totals[_key(bucket)] = slot_totals.get(_key(bucket), 0) + int(bucket.get("doc_count", 0))
        slot_summary_rows = [
            {"time_slot": name, "count": count, "share_pct": _pct(count, total)}
            for name, count in self._ordered(slot_totals, order)
        ]

        def bounded(node: dict[str, Any]) -> bool:
            return bool(node.get("sum_other_doc_count") or node.get("doc_count_error_upper_bound"))

        incomplete = bool(response.get("timed_out") or (response.get("_shards") or {}).get("failed"))
        root = aggs.get(definition.id) or {}
        rows_limited = incomplete or bounded(root)
        detail_limited = rows_limited
        rows: list[dict[str, Any]] = []
        detail_rows: list[dict[str, Any]] = []
        for bucket in root.get("buckets", []):
            level1 = _key(bucket)
            count = int(bucket.get("doc_count", 0))
            slot_counter: dict[str, int] = {}
            slots = bucket.get(definition.id + "_slot") or {}
            provinces = bucket.get(definition.id + "_prov") or {}
            rows_limited |= bounded(slots) or bounded(provinces)
            detail_limited |= bounded(provinces)
            for slot_bucket in slots.get("buckets", []):
                slot_counter[_key(slot_bucket)] = slot_counter.get(_key(slot_bucket), 0) + int(slot_bucket.get("doc_count", 0))
            month_counter: dict[str, int] = {}
            province_items: list[tuple[str, int, dict[str, int]]] = []
            for prov_bucket in provinces.get("buckets", []):
                province = _key(prov_bucket)
                province_count = int(prov_bucket.get("doc_count", 0))
                province_slots: dict[str, int] = {}
                months = prov_bucket.get(definition.id + "_month") or {}
                detail_limited |= bounded(months)
                rows_limited |= bounded(months)
                for month_bucket in months.get("buckets", []):
                    month = _key(month_bucket)
                    month_count = int(month_bucket.get("doc_count", 0))
                    month_counter[month] = month_counter.get(month, 0) + month_count
                    detail_slots = month_bucket.get(definition.id + "_slot4") or {}
                    detail_limited |= bounded(detail_slots)
                    rows_limited |= bounded(detail_slots)
                    for slot_bucket in detail_slots.get("buckets", []):
                        slot = _key(slot_bucket)
                        slot_count = int(slot_bucket.get("doc_count", 0))
                        province_slots[slot] = province_slots.get(slot, 0) + slot_count
                        detail_rows.append({
                            "level1": level1,
                            "province": province,
                            "month": month,
                            "time_slot": slot,
                            "count": slot_count,
                            "share_pct": _pct(slot_count, count),
                        })
                province_items.append((province, province_count, province_slots))
            province_items.sort(key=lambda item: (-item[1], item[0]))
            top_provinces = province_items[:top_n]
            slot_items = self._ordered(slot_counter, order)
            peak_slot = self._peak(slot_counter)
            peak_month = self._peak(month_counter)
            lead_province = top_provinces[0] if top_provinces else ("", 0, {})
            lead_slot = self._peak(lead_province[2])
            rows.append({
                "level1": level1,
                "count": count,
                "share_pct": _pct(count, total),
                "top_provinces": item_sep.join(
                    "%s %s%s" % (name, "{:,}".format(value), unit) for name, value, _ in top_provinces
                ),
                "top_province_share_pct": _pct(sum(value for _, value, _ in top_provinces), count),
                "top_month": "%s%s%s%s" % (peak_month[0], month_sep, "{:,}".format(peak_month[1]), unit),
                "peak_slot": "%s %.*f%%" % (peak_slot[0], digits, _pct(peak_slot[1], count, digits + 2)),
                "slot_mix": slot_sep.join(
                    "%s%.*f%%" % (name, digits, _pct(value, count, digits + 2)) for name, value in slot_items
                ),
                "province_slot_lead": "%s%s%s %.*f%%" % (
                    lead_province[0],
                    lead_sep,
                    lead_slot[0],
                    digits,
                    _pct(lead_slot[1], lead_province[1], digits + 2),
                ),
            })

        rows.sort(key=lambda row: (-row["count"], row["level1"]))
        detail_rows.sort(key=lambda row: (-row["count"], row["level1"], row["province"], row["month"], row["time_slot"]))
        return {
            "id": definition.id,
            "rows": rows,
            "detail_rows": detail_rows[:detail_limit],
            "detail_total": len(detail_rows),
            "rowset_coverage": {key: "limited" for key, is_limited in (
                ("rows", rows_limited),
                ("detail_rows", detail_limited or len(detail_rows) > detail_limit),
                ("slot_summary_rows", incomplete or bounded(aggs.get(definition.id + "_slot_all") or {})),
            ) if is_limited},
            "slot_summary_rows": slot_summary_rows,
            "total": total,
        }
