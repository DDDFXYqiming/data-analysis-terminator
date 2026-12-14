from __future__ import annotations

from typing import Any

from terminator.config.schema import MetricDefinition


def _rows(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    for key in ("items", "rows"):
        value = data.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    return []


def _share(row: dict[str, Any], sub_name: str, sub_key: str) -> float | None:
    total = row.get("count") or 0
    if not total:
        return None
    buckets = row.get(sub_name)
    if isinstance(buckets, list):
        for bucket in buckets:
            if str(bucket.get("key")) == sub_key:
                return round(float(bucket.get("count") or 0) * 100.0 / float(total), 2)
        return 0.0
    direct = row.get("%s_%s" % (sub_name, sub_key))
    if direct is not None:
        return round(float(direct) * 100.0 / float(total), 2)
    return None


def _stats_avg(row: dict[str, Any], sub_name: str) -> float | None:
    stats = row.get(sub_name)
    if isinstance(stats, dict) and stats.get("avg") is not None:
        return round(float(stats["avg"]), 2)
    return None


def _field(row: dict[str, Any], value_field: str) -> float | None:
    value = row.get(value_field)
    if value is None or isinstance(value, bool):
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


class Module:
    module = "region_flags"
    PARAM_KEYS = ("checks", "top_n")

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        inputs = context.get("metric_inputs") or {}
        top_n = int(definition.params.get("top_n", 3))
        result: dict[str, Any] = {"id": definition.id, "checks": {}}
        for check in definition.params.get("checks") or []:
            name = str(check.get("name") or "")
            if not name:
                continue
            source = str(check.get("source") or name)
            mode = str(check.get("mode") or "share")
            sub_name = str(check.get("sub_name") or "by_value")
            sub_key = str(check.get("sub_key") or "")
            value_field = str(check.get("value_field") or "")
            threshold = check.get("threshold")
            direction = str(check.get("direction") or "below")
            values: list[dict[str, Any]] = []
            for row in _rows(inputs.get(source) or {}):
                key = str(row.get("key") or "")
                if not key:
                    continue
                if mode == "count":
                    value = float(row.get("count") or 0)
                elif mode == "stats_avg":
                    value = _stats_avg(row, sub_name)
                elif mode == "field":
                    value = _field(row, value_field)
                else:
                    value = _share(row, sub_name, sub_key)
                if value is None:
                    continue
                values.append({"key": key, "value": value, "count": int(row.get("count") or 0)})
            if not values:
                result["checks"][name] = {"flagged": [], "flagged_count": 0, "rows": [], "province_count": 0}
                result["%s_names" % name] = []
                result["%s_count" % name] = 0
                result["%s_all" % name] = []
                continue
            ordered = sorted(values, key=lambda item: (-item["count"], item["key"]))
            flagged: list[dict[str, Any]] = []
            if threshold is not None:
                limit = float(threshold)
                for item in ordered:
                    if direction == "above" and item["value"] > limit:
                        flagged.append(item)
                    elif direction == "below" and item["value"] < limit:
                        flagged.append(item)
            by_value = sorted(values, key=lambda item: (-item["value"], item["key"]))
            result["checks"][name] = {
                "threshold": threshold,
                "direction": direction,
                "rows": ordered,
                "flagged": [item["key"] for item in flagged],
                "flagged_count": len(flagged),
                "flagged_rows": flagged,
                "top": by_value[:top_n],
                "bottom": list(reversed(by_value))[:top_n],
                "max": by_value[0],
                "min": by_value[-1],
                "province_count": len(values),
            }
            result["%s_names" % name] = [item["key"] for item in flagged]
            result["%s_count" % name] = len(flagged)
            result["%s_all" % name] = [item["key"] for item in ordered]
            result["%s_max_key" % name] = by_value[0]["key"]
            result["%s_max_value" % name] = by_value[0]["value"]
            result["%s_min_key" % name] = by_value[-1]["key"]
            result["%s_min_value" % name] = by_value[-1]["value"]
            result["%s_top_keys" % name] = [item["key"] for item in ordered[:top_n]]
            result["%s_top_values" % name] = [item["value"] for item in ordered[:top_n]]
        return result
