from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import labels
from terminator.config.schema import MetricDefinition


def _month(value: Any) -> str:
    return str(value or "")[:7]


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class Module:
    module = "category_anomaly_series"
    PARAM_KEYS = ("top_n",)

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> None:
        return None

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        inputs = context.get("metric_inputs") or {}
        board = inputs.get("board") or {}
        board = board if isinstance(board, dict) else {}
        levels = dict((labels(context).get("anomaly_board") or {}).get("levels") or {})
        level = str(levels.get("category") or "")
        prefix = "%s:" % level
        top_n = definition.int_param("top_n", default=6)
        totals = [
            {"month": _month(item.get("month")), "count": _int(item.get("count"))}
            for item in (board.get("totals") or [])
            if isinstance(item, dict) and _month(item.get("month"))
        ]
        totals.sort(key=lambda item: item["month"])
        grouped: dict[str, dict[str, int]] = {}
        for row in board.get("series_rows") or []:
            if not isinstance(row, dict):
                continue
            group = str(row.get("group") or "")
            month = _month(row.get("month"))
            if not level or not month or not group.startswith(prefix):
                continue
            name = group[len(prefix):]
            if not name:
                continue
            bucket = grouped.setdefault(name, {})
            bucket[month] = bucket.get(month, 0) + _int(row.get("count"))
        months = [item["month"] for item in totals]
        if not months:
            months = sorted({month for bucket in grouped.values() for month in bucket})
        ranked = sorted(grouped.items(), key=lambda item: (-sum(item[1].values()), item[0]))
        if top_n > 0:
            ranked = ranked[:top_n]
        categories = [name for name, _ in ranked]
        selected = set(categories)
        series_rows: list[dict[str, Any]] = []
        for name in categories:
            bucket = grouped.get(name) or {}
            for month in months:
                series_rows.append({"month": month, "group": name, "count": bucket.get(month, 0)})
        month_set = set(months)
        anomaly_points: list[dict[str, Any]] = []
        for row in board.get("rows") or []:
            if not isinstance(row, dict):
                continue
            if str(row.get("level") or "") != level:
                continue
            name = str(row.get("key") or "")
            month = _month(row.get("month"))
            if name not in selected or month not in month_set:
                continue
            anomaly_points.append({
                "month": month,
                "group": name,
                "count": _int(row.get("count")),
                "kind": str(row.get("kind") or ""),
                "mom_pct": row.get("mom_pct"),
            })
        anomaly_points.sort(key=lambda item: (-abs(float(item["mom_pct"] or 0)), item["month"], item["group"]))
        return {
            "id": definition.id,
            "series_rows": series_rows,
            "anomaly_points": anomaly_points,
            "totals": totals,
            "categories": categories,
        }
