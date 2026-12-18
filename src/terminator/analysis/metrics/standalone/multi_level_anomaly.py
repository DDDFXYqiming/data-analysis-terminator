from __future__ import annotations

from pathlib import Path
from typing import Any

from terminator.analysis.metrics._report_month import focus_month, selected_pair
from terminator.analysis.metrics.standalone._record_scan import label_text, labels
from terminator.config.schema import MetricDefinition


def _month(value: Any) -> str:
    return str(value or "")[:7]


def series_month(series: list[dict[str, Any]]) -> str:
    return series[-1]["month"] if series else ""


CAUSE_TYPES = (
    ("口径调整", ("口径", "统计", "分类", "归并", "映射")),
    ("组织调整", ("组织", "机构", "人员", "岗位", "撤并", "划转")),
    ("系统故障", ("系统", "故障", "接口", "升级", "宕机", "报错")),
    ("业务波动", ("业务", "活动", "需求", "促销", "量增", "量减")),
)


def _cause_type(cause: Any, board: dict[str, Any]) -> str:
    text = str(cause or "")
    for name, keys in (board.get("cause_types") or dict(CAUSE_TYPES)).items():
        if any(key in text for key in keys):
            return name
    return str(board.get("unknown_cause") or "待研判")


class Module:
    module = "multi_level_anomaly"
    PARAM_KEYS = (
        "anomaly_threshold",
        "calendar_interval",
        "category_field",
        "category_size",
        "feedback_path",
        "field",
        "grid_field",
        "grid_size",
        "province_field",
        "province_size",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        histogram: dict[str, Any] = {
            "date_histogram": {
                "field": str(params.get("field", "created_at")),
                "calendar_interval": str(params.get("calendar_interval", "month")),
                "format": "yyyy-MM",
                "min_doc_count": 0,
            },
            "aggs": {
                definition.id + "_category": {
                    "terms": {"field": str(params.get("category_field", "category")), "size": int(params.get("category_size", 40))}
                },
                definition.id + "_province": {
                    "terms": {"field": str(params.get("province_field", "region")), "size": int(params.get("province_size", 40))}
                },
                definition.id + "_grid": {
                    "terms": {"field": str(params.get("grid_field", "entity_id")), "size": int(params.get("grid_size", 200))}
                },
                definition.id + "_provgrid": {
                    "terms": {"field": str(params.get("province_field", "region")), "size": int(params.get("province_size", 40))},
                    "aggs": {
                        definition.id + "_pg": {
                            "terms": {"field": str(params.get("grid_field", "entity_id")), "size": int(params.get("grid_size", 200))}
                        }
                    },
                },
            },
        }
        return {
            "size": 0,
            "track_total_hits": True,
            "query": dict(context.get("query") or {"match_all": {}}),
            "aggs": {definition.id: histogram},
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = definition.params
        threshold = float(params.get("anomaly_threshold", 30))
        buckets = response.get("aggregations", {}).get(definition.id, {}).get("buckets", [])
        marks = labels(context)
        board = dict(marks.get("anomaly_board") or {})
        levels = dict(board.get("levels") or {})
        sources = dict(board.get("sources") or {})
        sources["province"] = str(sources.get("province") or "地区反馈")
        board["sources"] = sources
        feedback = self._feedback(definition, board)
        focus_key = focus_month(definition, context)

        def comparison(series):
            if not focus_key:
                return series
            current, prior = selected_pair(series, focus_key)
            return [prior, current] if prior is not None else []

        rows: list[dict[str, Any]] = []
        series_rows: list[dict[str, Any]] = []
        totals = [{"month": _month(bucket.get("key_as_string")), "count": bucket.get("doc_count", 0)} for bucket in buckets]
        series_rows.extend({"month": item["month"], "group": levels.get("total", ""), "count": item["count"]} for item in totals)
        rows.extend(self._level_rows(levels.get("total", ""), board.get("nationwide", ""), comparison(totals), threshold, feedback, board=board))
        level_series: dict[str, dict[str, list[dict[str, Any]]]] = {}
        grid_province: dict[str, str] = {}
        for month_bucket in buckets:
            for prov_bucket in month_bucket.get(definition.id + "_provgrid", {}).get("buckets", []):
                province_name = str(prov_bucket.get("key"))
                for grid_bucket in prov_bucket.get(definition.id + "_pg", {}).get("buckets", []):
                    grid_province.setdefault(str(grid_bucket.get("key")), province_name)
        for level, suffix, key_field in (
            (levels.get("category", ""), "_category", str(params.get("category_field", "category"))),
            (levels.get("province", ""), "_province", str(params.get("province_field", "region"))),
            (levels.get("grid", ""), "_grid", str(params.get("grid_field", "entity_id"))),
        ):
            grouped: dict[str, list[dict[str, Any]]] = {}
            for bucket in buckets:
                month = _month(bucket.get("key_as_string"))
                for sub in bucket.get(definition.id + suffix, {}).get("buckets", []):
                    grouped.setdefault(str(sub.get("key")), []).append({"month": month, "count": sub.get("doc_count", 0)})
            for key, series in grouped.items():
                series.sort(key=lambda item: item["month"])
                series_rows.extend({"month": item["month"], "group": "%s:%s" % (level, key), "count": item["count"]} for item in series)
                level_series.setdefault(level, {})[key] = series
                rows.extend(self._level_rows(level, key, comparison(series), threshold, feedback, key_field, grid_province, board))
        if not rows:
            candidate_series = level_series if not focus_key else {
                level: {group: current for group, items in groups.items()
                        if (current := [item for item in items if item["month"] == focus_key])}
                for level, groups in level_series.items()
            }
            rows.extend(self._cross_rows(candidate_series, feedback, board, params))
        rows.sort(key=lambda row: -abs(row.get("mom_pct") or 0))
        return {
            "id": definition.id,
            "rows": rows,
            "anomaly_count": len(rows),
            "series_rows": series_rows,
            "totals": totals,
            "coverage_start": totals[0]["month"] if totals else "",
            "coverage_end": totals[-1]["month"] if totals else "",
            "focus_month": focus_key,
            "threshold": threshold,
            "feedback_count": sum(row["cause_source"] == sources["province"] for row in rows),
            "level_count": len({row["level"] for row in rows}),
        }

    def _cross_rows(
        self,
        level_series: dict[str, dict[str, list[dict[str, Any]]]],
        feedback: dict[tuple, dict[str, Any]],
        board: dict[str, Any],
        params: dict[str, Any],
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        levels = dict(board.get("levels") or {})
        kinds = dict(board.get("kinds") or {})
        causes = dict(board.get("causes") or {})
        sources = dict(board.get("sources") or {})
        shapes = dict(board.get("amplitude") or {})
        provinces = level_series.get(levels.get("province", ""), {})
        totals = {key: sum(item["count"] for item in series) for key, series in provinces.items()}
        if totals:
            average = sum(totals.values()) / len(totals)
            for key, value in totals.items():
                if not average:
                    continue
                ratio = value / average
                kind = ""
                if ratio >= 2:
                    kind = str(kinds.get("high") or "")
                elif ratio <= 0.5:
                    kind = str(kinds.get("low") or "")
                if not kind:
                    continue
                match = feedback.get((key, "*"), {})
                cause = str(match.get("cause") or "")
                rows.append({
                    "level": levels.get("province", ""),
                    "key": key,
                    "key_field": str(params.get("province_field", "region")),
                    "month": _month(series_month(provinces[key])),
                    "count": value,
                    "previous": None,
                    "mom_pct": round((ratio - 1) * 100, 2),
                    "amplitude": str(shapes.get("province") or "%.2f 倍") % ratio,
                    "kind": kind,
                    "province": key,
                    "category": "",
                    "cause": cause or str(causes.get("province_missing") or ""),
                    "cause_type": _cause_type(cause, board),
                    "cause_source": sources["province"] if cause else str(sources.get("pending") or ""),
                })
        categories = level_series.get(levels.get("category", ""), {})
        totals = {key: sum(item["count"] for item in series) for key, series in categories.items()}
        overall = sum(totals.values())
        if overall:
            for key, value in totals.items():
                share = value / overall * 100
                if share <= 90:
                    continue
                rows.append({
                    "level": levels.get("category", ""),
                    "key": key,
                    "key_field": str(params.get("category_field", "category")),
                    "month": _month(series_month(categories[key])),
                    "count": value,
                    "previous": None,
                    "mom_pct": None,
                    "amplitude": str(shapes.get("category") or "%.2f%%") % share,
                    "kind": str(kinds.get("structure") or "占比集中"),
                    "province": str(board.get("nationwide") or ""),
                    "category": key,
                    "cause": str(causes.get("structure") or ""),
                    "cause_type": _cause_type(causes.get("structure"), board),
                    "cause_source": str(sources.get("rule") or ""),
                })
        return rows

    def _level_rows(
        self,
        level: str,
        key: str,
        series: list[dict[str, Any]],
        threshold: float,
        feedback: dict[tuple, dict[str, Any]],
        key_field: str = "",
        grid_province: dict[str, str] | None = None,
        board: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        board = board or {}
        levels = dict(board.get("levels") or {})
        kinds = dict(board.get("kinds") or {})
        causes = dict(board.get("causes") or {})
        sources = dict(board.get("sources") or {})
        rows = []
        for index, item in enumerate(series):
            if index == 0:
                continue
            before = series[index - 1]["count"]
            if not before:
                continue
            mom = round((item["count"] - before) / before * 100, 2)
            if abs(mom) < threshold:
                continue
            province = key if level == levels.get("province") else str(board.get("nationwide") or "")
            if level == levels.get("grid"):
                province = (grid_province or {}).get(str(key), "")
            category = key if level == levels.get("category") else ""
            match = feedback.get((province, item["month"])) or feedback.get((province, "*"))
            cause = (match or {}).get("cause") or ""
            if cause and level == levels.get("grid"):
                cause = str(causes.get("grid_prefix") or "") + cause
            rows.append({
                "level": level,
                "key": key,
                "key_field": key_field,
                "month": item["month"],
                "count": item["count"],
                "previous": before,
                "mom_pct": mom,
                "amplitude": "%+.2f%%" % mom,
                "kind": str(kinds.get("rise") or "") if mom > 0 else str(kinds.get("fall") or ""),
                "province": province or (match or {}).get("province", ""),
                "category": category,
                "cause": cause or str(causes.get("province_missing") or ""),
                "cause_type": _cause_type(cause, board),
                "cause_source": sources["province"] if cause else str(sources.get("pending") or ""),
            })
        return rows

    def _feedback(self, definition: MetricDefinition, board: dict[str, Any] | None = None) -> dict[tuple, dict[str, Any]]:
        columns = dict((board or {}).get("feedback_columns") or {})
        path_text = str(definition.params.get("feedback_path") or "")
        if not path_text:
            return {}
        path = Path(path_text)
        if not path.exists():
            return {}
        try:
            import openpyxl

            workbook = openpyxl.load_workbook(path, data_only=True, read_only=True)
        except Exception:
            return {}
        result: dict[tuple, dict[str, Any]] = {}
        for sheet in workbook.worksheets:
            header: list[str] = []
            for row in sheet.iter_rows(values_only=True):
                values = ["" if cell is None else str(cell) for cell in row]
                if not any(values):
                    continue
                if not header:
                    header = values
                    continue
                record = dict(zip(header, values))
                province = str(record.get(columns.get("province") or "") or "").strip()
                period = str(record.get(columns.get("period") or "") or "").strip()
                cause = str(record.get(columns.get("cause") or "") or "").strip()
                if not province:
                    continue
                item = {"province": province, "period": period, "cause": cause}
                if "-" in period and len(period) >= 11:
                    start, _, end = period.partition("-")
                    for month in range(int(start[4:6]), int(end[4:6]) + 1):
                        result[(province, "%s-%02d" % (start[:4], month))] = item
                elif len(period) == 6:
                    result[(province, "%s-%s" % (period[:4], period[4:6]))] = item
                result[(province, "*")] = item
        workbook.close()
        return result
