from __future__ import annotations

from typing import Any

from terminator.analysis.metrics.standalone._record_scan import label_map
from terminator.config.schema import MetricDefinition


def _number(value: Any) -> str:
    number = float(value)
    text = ("%.2f" % number).rstrip("0").rstrip(".")
    whole, dot, fraction = text.partition(".")
    return "{:,}".format(int(whole)) + dot + fraction


def _months(response: dict[str, Any], metric_id: str) -> list[dict[str, Any]]:
    buckets = response.get("aggregations", {}).get(metric_id, {}).get("buckets", [])
    rows = []
    for bucket in buckets:
        row = {"month": str(bucket.get("key_as_string", ""))[:7], "count": bucket.get("doc_count", 0)}
        stats = bucket.get(metric_id + "_stats") or bucket.get("doc_values") or {}
        if isinstance(stats, dict) and stats.get("count"):
            row["avg"] = round(float(stats.get("avg") or 0), 2)
        rows.append(row)
    return rows


def _focus_month(context: dict[str, Any]) -> str:
    month = str(context.get("target_month") or "").strip()
    if len(month) == 6 and month.isdigit():
        return "%s-%s" % (month[:4], month[4:])
    return ""


class Module:
    module = "trend_stats"
    PARAM_SCHEMA = {
        "anomaly_threshold": {"type": "number", "desc": "异常环比阈值（%）"},
        "group_field": {"type": "string", "desc": "分组字段"},
        "group_size": {"type": "integer", "desc": "每期分组数上限"},
        "growth_threshold": {"type": "number", "desc": "增长阈值（%）"},
        "outlier_ratio": {"type": "number", "desc": "离群判定倍数"},
        "stats_field": {"type": "string", "desc": "计算均值的数值字段"},
        "top_n": {"type": "integer", "desc": "每个分组展示的地区数"},
    }
    PARAM_KEYS = (
        "unit_text",
        "anomaly_threshold",
        "calendar_interval",
        "exclude",
        "field",
        "group_field",
        "group_size",
        "growth_threshold",
        "outlier_ratio",
        "stats_field",
        "growth_top_n",
        "parent_field",
        "province_field",
        "province_size",
        "top_n",
    )

    @staticmethod
    def _excluded(definition: MetricDefinition) -> set[str]:
        return set(definition.text_list_param("exclude"))

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        field = str(definition.params.get("field", "created_at"))
        interval = str(definition.params.get("calendar_interval", "month"))
        group_field = definition.params.get("group_field")
        group_size = int(definition.params.get("group_size", 20))
        province_field = str(definition.params.get("province_field") or "")
        histogram: dict[str, Any] = {"date_histogram": {"field": field, "calendar_interval": interval}}
        stats_field = str(definition.params.get("stats_field") or "")
        parent_field = str(definition.params.get("parent_field") or "")
        aggs: dict[str, Any] = {definition.id: histogram}
        if group_field:
            group_terms: dict[str, Any] = {"terms": {"field": str(group_field), "size": group_size}}
            if excluded := self._excluded(definition):
                group_terms["terms"]["exclude"] = sorted(excluded)
            group_aggs: dict[str, Any] = {}
            if parent_field:
                group_aggs["parent"] = {"terms": {"field": parent_field, "size": 1}}
            if province_field:
                group_aggs[definition.id + "_prov"] = {"terms": {"field": province_field, "size": max(1, definition.int_param("province_size", default=10))}}
            if group_aggs:
                group_terms["aggs"] = group_aggs
            histogram["aggs"] = {definition.id + "_group": group_terms}
        if parent_field and group_field:
            aggs[definition.id + "_level1"] = {"terms": {"field": parent_field, "size": 20}}
        if stats_field:
            histogram.setdefault("aggs", {})[definition.id + "_stats"] = {"stats": {"field": stats_field}}
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": aggs,
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        rows = _months(response, definition.id)
        if not rows:
            return self._empty(definition)
        marks = label_map(context, "trend")
        return self._assemble(definition, response, rows, _focus_month(context), marks)

    def _empty(self, definition: MetricDefinition) -> dict[str, Any]:
        return {"id": definition.id, "rows": [], "total": 0, "average": 0, "month_count": 0, "peak": {}, "valley": {}, "latest": {}, "mom_pct": None}

    def _assemble(self, definition: MetricDefinition, response: dict[str, Any], rows: list[dict[str, Any]], focus: str, marks: dict[str, Any]) -> dict[str, Any]:
        unit = definition.text_param("unit_text", default="条")
        params = definition.params
        growth_threshold = float(params.get("growth_threshold", 30))
        summary_rows = self._outliers(self._group_summary(response, definition, focus, marks), float(params.get("outlier_ratio", 2.0)), marks)
        level1_totals = self._level1_totals(response, definition)
        totals = self._totals(rows, focus)
        series = self._series(response, definition)
        growth_limit = max(0, definition.int_param("growth_top_n", default=5))
        growth_all = self._growth(response, definition)
        growth_rows = [row for row in growth_all if row["growth_pct"] > growth_threshold]
        if growth_all:
            fastest = growth_all[0]
        else:
            fastest = {}
        if growth_rows:
            top = growth_rows[0]
            growth_finding = f"最新月环比增幅超过%s%%的二级分类共%s个，增幅最高的是%s：%s{unit}增至%s{unit}（%+.2f%%）。" % (
                _number(growth_threshold), _number(len(growth_rows)), top["key"],
                _number(top["previous"]), _number(top["count"]), top["growth_pct"],
            )
        elif fastest:
            growth_finding = f"最新月没有环比增幅超过%s%%的二级分类；增幅相对最高的是%s，由%s{unit}增至%s{unit}（%+.2f%%）。仅两个月数据，不据此判断长期趋势。" % (
                _number(growth_threshold), fastest["key"], _number(fastest["previous"]), _number(fastest["count"]), fastest["growth_pct"],
            )
        else:
            growth_finding = "最新月没有可比较的二级分类环比数据。"
        return {
            "id": definition.id,
            "series_rows": series,
            "group_summary_rows": summary_rows,
            "outlier_text": self._outlier_text(summary_rows, marks),
            "growth_rows": growth_rows,
            "growth_top_rows": growth_all[: growth_limit],
            "growth_count": len(growth_rows),
            "growth_top": growth_rows[0] if growth_rows else {},
            "growth_list": "；".join(
                f"%s由%s{unit}增至%s{unit}（%+.2f%%）" % (row["key"], "{:,}".format(row["previous"]), "{:,}".format(row["count"]), row["growth_pct"])
                for row in growth_rows[: growth_limit]
            ),
            "anomaly_rows": self._anomalies(rows, float(params.get("anomaly_threshold", 30)), marks),
            "growth_threshold": growth_threshold,
            "growth_finding": growth_finding,
            "level1_totals": level1_totals,
            "level1_total": sum(level1_totals.values()),
            "top3_share_all_pct": round(sum(row.get("share_all_pct") or 0 for row in summary_rows[:3]), 2),
            "latest_month": rows[-1]["month"],
            **self._extremes(series),
            **totals,
        }

    def _extremes(self, series: list[dict[str, Any]]) -> dict[str, Any]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in series:
            grouped.setdefault(row["group"], []).append(row)
        moves = []
        for group, items in grouped.items():
            items.sort(key=lambda item: item["month"])
            for index in range(1, len(items)):
                before, after = items[index - 1]["count"], items[index]["count"]
                if not before:
                    continue
                moves.append({"group": group, "month": items[index]["month"], "count": after, "mom_pct": round((after - before) / before * 100, 2)})
        if not moves:
            return {"top_rise": {}, "top_fall": {}}
        return {"top_rise": max(moves, key=lambda row: row["mom_pct"]), "top_fall": min(moves, key=lambda row: row["mom_pct"])}

    def _totals(self, rows: list[dict[str, Any]], focus: str) -> dict[str, Any]:
        counts = [row["count"] for row in rows]
        total = sum(counts)
        latest = rows[-1]
        previous = rows[-2] if len(rows) > 1 else None
        if focus:
            for index, row in enumerate(rows):
                if row["month"] == focus:
                    latest = row
                    previous = rows[index - 1] if index > 0 else None
                    break
        mom = round((latest["count"] - previous["count"]) / previous["count"] * 100, 2) if previous and previous["count"] else None
        for index, row in enumerate(rows, 1):
            row["mom_pct"] = round((row["count"] - rows[index - 2]["count"]) / rows[index - 2]["count"] * 100, 2) if index > 1 and rows[index - 2]["count"] else None
        return {
            "rows": rows,
            "total": total,
            "average": int(round(total / len(rows))),
            "month_count": len(rows),
            "peak": max(rows, key=lambda row: row["count"]),
            "valley": min(rows, key=lambda row: row["count"]),
            "latest": latest,
            "mom_pct": mom,
        }

    def _outlier_text(self, summary_rows: list[dict[str, Any]], marks: dict[str, Any]) -> str:
        if not summary_rows:
            return ""
        high_key = str(marks.get("high") or "")
        low_key = str(marks.get("low") or "")
        high = [str(row.get("group")) for row in summary_rows if row.get("outlier") == high_key]
        low = [str(row.get("group")) for row in summary_rows if row.get("outlier") == low_key]
        template = str(marks.get("outlier_text") or "")
        if not template:
            return ""
        return template % (
            len(high), ("（" + "、".join(high) + "）") if high else "",
            len(low), ("（" + "、".join(low[:5]) + ("等" if len(low) > 5 else "") + "）") if low else "",
        )

    def _trend(self, mom: float | None, marks: dict[str, Any]) -> str:
        if mom is not None and mom > 5:
            return str(marks.get("rise") or "")
        if mom is not None and mom < -5:
            return str(marks.get("fall") or "")
        return str(marks.get("flat") or "")

    def _growth(self, response: dict[str, Any], definition: MetricDefinition) -> list[dict[str, Any]]:
        buckets = response.get("aggregations", {}).get(definition.id, {}).get("buckets", [])
        if len(buckets) < 2:
            return []
        name = definition.id + "_group"
        latest = buckets[-1].get(name, {}).get("buckets", [])
        previous = {str(bucket.get("key")): bucket.get("doc_count", 0) for bucket in buckets[-2].get(name, {}).get("buckets", [])}
        rows = []
        excluded = self._excluded(definition)
        for bucket in latest:
            key = str(bucket.get("key"))
            if key in excluded:
                continue
            count = bucket.get("doc_count", 0)
            before = previous.get(key, 0)
            if not before:
                continue
            growth = round((count - before) / before * 100, 2)
            rows.append({"key": key, "count": count, "previous": before, "growth_pct": growth})
        rows.sort(key=lambda row: -row["growth_pct"])
        return rows

    def _series(self, response: dict[str, Any], definition: MetricDefinition) -> list[dict[str, Any]]:
        if not definition.params.get("group_field"):
            return []
        name = definition.id + "_group"
        rows = []
        excluded = self._excluded(definition)
        for bucket in response.get("aggregations", {}).get(definition.id, {}).get("buckets", []):
            month = str(bucket.get("key_as_string", ""))[:7]
            for sub in bucket.get(name, {}).get("buckets", []):
                if str(sub.get("key")) in excluded:
                    continue
                rows.append({"month": month, "group": str(sub.get("key")), "count": sub.get("doc_count", 0)})
        totals: dict[str, int] = {}
        for row in rows:
            totals[row["month"]] = totals.get(row["month"], 0) + row["count"]
        by_month: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_month.setdefault(row["month"], []).append(row)
        for month, items in by_month.items():
            items.sort(key=lambda item: -item["count"])
            for index, row in enumerate(items, 1):
                row["rank"] = index
                row["share_pct"] = round(row["count"] / totals[month] * 100, 2) if totals[month] else None
        return rows

    def _group_summary(self, response: dict[str, Any], definition: MetricDefinition, focus: str = "", marks: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        marks = marks or {}
        if not definition.params.get("group_field"):
            return []
        name = definition.id + "_group"
        province_name = definition.id + "_prov"
        top_n = max(0, definition.int_param("top_n", default=3))
        grouped: dict[str, list[dict[str, Any]]] = {}
        parents: dict[str, str] = {}
        provinces: dict[str, list[str]] = {}
        excluded = self._excluded(definition)
        for bucket in response.get("aggregations", {}).get(definition.id, {}).get("buckets", []):
            month = str(bucket.get("key_as_string", ""))[:7]
            for sub in bucket.get(name, {}).get("buckets", []):
                key = str(sub.get("key"))
                if key in excluded:
                    continue
                grouped.setdefault(key, []).append({"month": month, "count": sub.get("doc_count", 0)})
                if key not in provinces:
                    provinces[key] = [str(item.get("key")) for item in (sub.get(province_name) or {}).get("buckets", [])][:top_n]
                if key not in parents:
                    parent_buckets = (sub.get("parent") or {}).get("buckets") or []
                    if parent_buckets:
                        parents[key] = str(parent_buckets[0].get("key"))
        rows = []
        for key, series in grouped.items():
            counts = [item["count"] for item in series]
            total = sum(counts)
            peak = max(series, key=lambda item: item["count"])
            valley = min(series, key=lambda item: item["count"])
            latest = series[-1]["count"]
            before = series[-2]["count"] if len(series) > 1 else 0
            if focus:
                for index, item in enumerate(series):
                    if item["month"] == focus:
                        latest = item["count"]
                        before = series[index - 1]["count"] if index > 0 else 0
                        break
            mom = round((latest - before) / before * 100, 2) if before else None
            trend = self._trend(mom, marks)
            rows.append({
                "group": key,
                "total": total,
                "average": int(round(total / len(series))),
                "month_count": len(series),
                "peak_month": peak["month"],
                "peak_count": peak["count"],
                "valley_month": valley["month"],
                "valley_count": valley["count"],
                "latest": latest,
                "mom_pct": mom,
                "trend": trend,
                "level1": parents.get(key, ""),
                "top_provinces": "\u3001".join(provinces.get(key, [])),
            })
        rows.sort(key=lambda row: -row["total"])
        grand = sum(row["total"] for row in rows) or 0
        hits = (response.get("hits") or {}).get("total") or 0
        sample_total = int(hits.get("value", 0) if isinstance(hits, dict) else hits)
        level1_totals = self._level1_totals(response, definition)
        for index, row in enumerate(rows, 1):
            level1_total = level1_totals.get(row["level1"], 0)
            row["rank"] = index
            row["share_pct"] = round(row["total"] / grand * 100, 2) if grand else None
            row["level1_total"] = level1_total
            row["share_all_pct"] = round(row["total"] / sample_total * 100, 2) if sample_total else None
            row["share_of_level1_pct"] = round(row["total"] / level1_total * 100, 2) if level1_total else None
        return rows

    def _level1_totals(self, response: dict[str, Any], definition: MetricDefinition) -> dict[str, int]:
        buckets = response.get("aggregations", {}).get(definition.id + "_level1", {}).get("buckets", [])
        return {str(bucket.get("key")): int(bucket.get("doc_count") or 0) for bucket in buckets}

    def _outliers(self, rows: list[dict[str, Any]], ratio: float, marks: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        marks = marks or {}
        if not rows:
            return rows
        counts = [row["total"] for row in rows]
        average = sum(counts) / len(counts)
        total = sum(counts) or 1
        for row in rows:
            row["share_pct"] = round(row["total"] / total * 100, 2)
            row["vs_average"] = round(row["total"] / average, 2) if average else None
            row["vs_average_pct"] = round(row["total"] / average * 100, 2) if average else None
            if average and row["total"] > average * ratio:
                row["outlier"] = str(marks.get("high") or "")
            elif average and row["total"] < average / ratio:
                row["outlier"] = str(marks.get("low") or "")
            else:
                row["outlier"] = ""
        return rows

    def _anomalies(self, rows: list[dict[str, Any]], threshold: float, marks: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        marks = marks or {}
        result = []
        for index, row in enumerate(rows):
            mom = row.get("mom_pct")
            if mom is None or index == 0:
                continue
            if abs(mom) < threshold:
                continue
            kind = str(marks.get("surge") or "") if mom > 0 else str(marks.get("plunge") or "")
            result.append({
                "month": row.get("month"),
                "count": row.get("count"),
                "previous": rows[index - 1].get("count"),
                "mom_pct": mom,
                "kind": kind,
                "amplitude": "%+.2f%%" % mom,
            })
        return result
