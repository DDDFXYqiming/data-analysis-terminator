"""Explicit adapters for scalar local files; the original Elasticsearch queries stay untouched."""
from __future__ import annotations

from datetime import date, timedelta
from math import isfinite
from typing import Any, Callable, NamedTuple

from terminator.analysis.portable.definition import AnalysisSpec, Condition, Dimension, Measure, Sort
from terminator.analysis.portable.query import MAX_GROUPS
from terminator.config.schema import MetricDefinition


class LegacyAdapter(NamedTuple):
    plan: Callable[[dict[str, Any]], AnalysisSpec]
    response: Callable[[MetricDefinition, dict[str, Any], dict[str, Any]], dict[str, Any]]
    note: str
    prepare: Callable[[MetricDefinition, dict[str, Any]], dict[str, Any]] | None = None


def _total_plan(params: dict) -> AnalysisSpec:
    return AnalysisSpec(measures=[Measure(key="records", op="count")])


def _filter_plan(params: dict) -> AnalysisSpec:
    field = params.get("field")
    op = params.get("operator", "missing")
    if op == "range":
        raw = params.get("range")
        if not isinstance(raw, dict) or not raw or not set(raw) <= {"gt", "gte", "lt", "lte"}:
            raise ValueError("本地范围统计只接受 gt/gte/lt/lte 边界，不支持 Elasticsearch 原生参数")
        conditions = [Condition(field=field, op=bound, value=value) for bound, value in raw.items()]
    elif op in ("missing", "exists", "term"):
        conditions = [Condition(field=field, op={"missing": "is_null", "exists": "not_null", "term": "eq"}[op],
                                value=params.get("value") if op == "term" else None)]
    else:
        raise ValueError("本地条件计数只支持有值、缺失、精确匹配、范围")
    # The condition applies only to the numerator. Total remains the whole permitted period.
    return AnalysisSpec(measures=[Measure(key="matching", op="count", where=conditions)])


def _terms_plan(params: dict) -> AnalysisSpec:
    if params.get("base_filter") is not None or params.get("exclude"):
        raise ValueError("本地字段分组不支持原生 ES 筛选或排除值，请用通用聚合明确配置筛选")
    size = params.get("size", 50)
    if type(size) is not int or not 1 <= size <= 100_000:
        raise ValueError("本地字段分组的显示数量须为 1 至 100000 的整数")
    return AnalysisSpec(dimensions=[Dimension(key="key", field=params.get("field"))],
                        measures=[Measure(key="count", op="count")],
                        sort=[Sort(key="count", order="desc")])


def _hits(result: dict) -> dict:
    return {"total": {"value": result["total"], "relation": "eq"}}


def _total_response(definition: MetricDefinition, result: dict, _context: dict) -> dict:
    return {"hits": _hits(result)}


def _filter_response(definition: MetricDefinition, result: dict, _context: dict) -> dict:
    rows = result["items"]
    return {"hits": _hits(result), "aggregations": {
        definition.id: {"doc_count": rows[0]["matching"] if rows else 0},
    }}


def _terms_response(definition: MetricDefinition, result: dict, _context: dict) -> dict:
    # Missing values are not legacy terms buckets, but still count in the denominator.
    size = definition.params.get("size", 50)
    ranked = [row for row in result["items"] if row["key"] is not None]
    return {"hits": _hits(result), "aggregations": {definition.id: {
        "buckets": [{"key": row["key"], "doc_count": row["count"]} for row in ranked[:size]],
        "sum_other_doc_count": sum(row["count"] for row in ranked[size:]),
        "doc_count_error_upper_bound": 0,
    }}}


_CALENDAR_GRAINS = {
    "day": "day", "1d": "day", "week": "week", "1w": "week",
    "month": "month", "1M": "month", "quarter": "quarter", "1q": "quarter", "year": "year", "1y": "year",
}
_EPOCH = date(1970, 1, 1)


def _monthly_plan(params: dict) -> AnalysisSpec:
    if params.get("breakdowns"):
        raise ValueError("本地旧月度对比仅支持无月内子分组的计数；组合分组请改用通用聚合")
    return _date_histogram_plan({**params, "calendar_interval": "month"})


def _date_grain(params: dict) -> str:
    interval = params.get("calendar_interval", "day")
    if not isinstance(interval, str) or interval not in _CALENDAR_GRAINS:
        raise ValueError("本地旧直方图仅支持日、周、月、季度、年；更细粒度请另选统计口径")
    return _CALENDAR_GRAINS[interval]


def _date_histogram_plan(params: dict) -> AnalysisSpec:
    if params.get("time_zone") is not None or params.get("offset") is not None:
        raise ValueError("本地旧直方图只复用原生 UTC 分桶，时区或偏移请改用明确的连续周期")
    return AnalysisSpec(dimensions=[Dimension(key="period", field=params.get("field", "timestamp"), grain=_date_grain(params))],
                        measures=[Measure(key="count", op="count")])


def _date_bounds(key: str, grain: str) -> date:
    if grain == "quarter":
        return date(int(key[:4]), (int(key[-1]) - 1) * 3 + 1, 1)
    return date.fromisoformat(key + ({"month": "-01", "year": "-01-01"}.get(grain, "")))


def _next_bucket(day: date, grain: str) -> date:
    step = {"month": 1, "quarter": 3, "year": 12}.get(grain)
    if step is None:
        return day + timedelta(days=7 if grain == "week" else 1)
    year, month0 = divmod(day.year * 12 + day.month - 1 + step, 12)
    return date(year, month0 + 1, 1)


def _date_histogram_response(definition: MetricDefinition, result: dict, _context: dict) -> dict:
    monthly = definition.module == "monthly_comparison"
    grain = "month" if monthly else _date_grain(definition.params)
    counts = {_date_bounds(row["period"], grain): row["count"] for row in result["items"] if row["period"] is not None}
    buckets = []
    if counts:
        current, last = min(counts), max(counts)
        while True:
            if len(buckets) >= MAX_GROUPS:
                raise ValueError(f"连续日期分组超过 {MAX_GROUPS} 桶，请缩小范围或选择更粗粒度")
            buckets.append({"key": (current - _EPOCH).days * 86_400_000,
                            "key_as_string": current.isoformat()[:7 if monthly else 10],
                            "doc_count": counts.get(current, 0)})
            if current == last:
                break
            current = _next_bucket(current, grain)
    return {"aggregations": {definition.id: {"buckets": buckets}}}


def _filtered_share_params(definition: MetricDefinition, context: dict) -> dict:
    from terminator.analysis.metrics.standalone.filtered_share import excluded_values

    field = definition.text_param("field", default="topic")
    hit_field = definition.text_param("hit_field", default="topic")
    size = definition.params.get("size", 50)
    types = context["data_profile"].get("field_types") or {}
    if any(types.get(key) not in {"string", "keyword"} for key in (field, hit_field)):
        raise ValueError("本地双口径占比只支持声明为单值文本的分组列与命中列")
    if type(size) is not int or not 1 <= size <= MAX_GROUPS:
        raise ValueError(f"本地双口径占比显示数量须为 1 至 {MAX_GROUPS} 的整数")
    exclusions = list(dict.fromkeys(excluded_values(definition, context, hit_field)))
    if len(exclusions) > 15:
        raise ValueError("本地双口径占比最多支持 15 个明确的排除值")
    return {"field": field, "hit_field": hit_field, "exclude": exclusions, "size": size}


def _filtered_share_plan(params: dict) -> AnalysisSpec:
    hit = params["hit_field"]
    predicates = [Condition(field=hit, op="not_null"),
                  *(Condition(field=hit, op="ne", value=v) for v in params["exclude"])]
    return AnalysisSpec(dimensions=[Dimension(key="key", field=params["field"])],
                        measures=[Measure(key="count", op="count"), Measure(key="hit", op="count", where=predicates)],
                        sort=[Sort(key="count", order="desc")])


def _filtered_share_response(definition: MetricDefinition, result: dict, context: dict) -> dict:
    params = _filtered_share_params(definition, context)
    exclusions = set(params["exclude"])
    ordered = [row for row in result["items"] if row["key"] is not None and row["key"] not in exclusions]
    return {"hits": _hits(result), "aggregations": {
        definition.id: {"buckets": [{"key": row["key"], "doc_count": row["count"]} for row in ordered[:params["size"]]]},
        # Hit denominator spans the entire permitted scope, not the displayed buckets.
        definition.id + "_hit": {"doc_count": sum(row["hit"] for row in result["items"])},
    }}


def _stats_ranges(params: dict) -> list[dict]:
    bins = params.get("ranges", [])
    if not isinstance(bins, list) or len(bins) > 19:
        raise ValueError("本地数值区间最多支持 19 个显式命名的有限区间")
    names, order = set(), []
    for item in bins:
        if not isinstance(item, dict) or not set(item) <= {"key", "from", "to"}:
            raise ValueError("本地数值区间只接受 key、from、to")
        name = item.get("key")
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("每个数值区间须有唯一的非空 key")
        names.add(name)
        bounds = {k: v for k, v in item.items() if k != "key"}
        if not bounds or any(type(v) not in (float, int) or abs(v) >= 10**26 or not isfinite(v) for v in bounds.values()):
            raise ValueError("数值区间至少要有一个有效数值边界，不支持原生 ES 格式")
        lo, hi = bounds.get("from", float("-inf")), bounds.get("to", float("inf"))
        if lo >= hi:
            raise ValueError("数值区间须从小到大（下界含、上界不含）")
        order.append((lo, hi))
    if order != sorted(order):
        raise ValueError("请按区间起点、终点升序设置，以保留旧版区间输出顺序")
    return bins


def _stats_names(definition: MetricDefinition) -> tuple[str, str]:
    stats = str(definition.params.get("stats_name", f"{definition.id}_stats"))
    buckets = str(definition.params.get("bucket_name", f"{definition.id}_bucket"))
    if stats == buckets and definition.params.get("ranges"):
        raise ValueError("统计名与区间桶名称不能相同")
    return stats, buckets


def _stats_range_plan(params: dict) -> AnalysisSpec:
    field = params.get("field")
    measures = [Measure(key=op, op=op, field=field) for op in ("count", "min", "max", "avg", "sum")]
    for i, entry in enumerate(_stats_ranges(params)):
        conditions = [Condition(field=field, op=op, value=entry[key])
                      for key, op in (("from", "gte"), ("to", "lt")) if key in entry]
        measures.append(Measure(key=f"bin_{i}", op="count", where=conditions))
    return AnalysisSpec(measures=measures)


def _stats_range_response(definition: MetricDefinition, result: dict, _context: dict) -> dict:
    stats_name, bucket_name = _stats_names(definition)
    row = result["items"][0]
    values = {key: float(row[key]) if row[key] is not None else None for key in ("min", "max", "avg", "sum")}
    if not row["count"]:
        values["sum"] = 0.0
    agg = {stats_name: {"count": row["count"], **values}}
    if bounds := _stats_ranges(definition.params):
        agg[bucket_name] = {"buckets": [{**{k: (float(v) if k != "key" else v) for k, v in entry.items()},
                                        "doc_count": row[f"bin_{i}"]} for i, entry in enumerate(bounds)]}
    return {"aggregations": agg}


def _stats_prepare(definition: MetricDefinition, _context: dict) -> dict:
    _stats_names(definition)
    return definition.params


LOCAL_ADAPTERS = {
    "date_histogram": LegacyAdapter(_date_histogram_plan, _date_histogram_response,
                                    "本地仅按原旧版 UTC 的日、周、月、季度、年分桶；其他时区请核对连续周期"),
    "monthly_comparison": LegacyAdapter(_monthly_plan, _date_histogram_response,
                                        "本地可复用旧版 UTC 月度计数；月内子分组不自动转换"),
    "filtered_share": LegacyAdapter(_filtered_share_plan, _filtered_share_response,
                                    "本地支持单值文本的全量与命中双分母，最多 15 个明确排除值", _filtered_share_params),
    "stats_range": LegacyAdapter(_stats_range_plan, _stats_range_response,
                                  "本地支持数值字段、明确命名且已排序的开闭区间（最多 19 个）", _stats_prepare),
    "count_total": LegacyAdapter(_total_plan, _total_response, "本地按当前统计范围统计记录行数"),
    "filter_count": LegacyAdapter(_filter_plan, _filter_response, "本地按声明的单值字段统计有值、缺失、精确匹配或范围"),
    "terms_distribution": LegacyAdapter(_terms_plan, _terms_response, "本地支持单值文本或整数的分组、排名和占比，不支持原生 ES 筛选或排除值"),
}
