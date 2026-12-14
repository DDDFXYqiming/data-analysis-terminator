from __future__ import annotations

from typing import Any

from terminator.config.schema import (
    AgeData,
    DurationStats,
    ImplicitData,
    MonthlyData,
    ProvinceData,
    ReportData,
)
from terminator.logger import get_logger

logger = get_logger()


def normalize_aggregations(
    metric_results: dict[str, dict[str, Any]], by_chapter: dict[str, tuple[str, ...]],
) -> ReportData:
    data = ReportData(metric_results=metric_results)
    assigned = {mid for ids in by_chapter.values() for mid in ids}
    data.raw.update({
        chapter: {mid: metric_results[mid] for mid in ids}
        for chapter, ids in by_chapter.items()
    })
    shared = {mid: result for mid, result in metric_results.items() if mid not in assigned}
    if shared:
        data.raw["_shared_metrics"] = shared

    for results in tuple(data.raw.values()):
        _apply_metric_results(data, results)

    return data


def _apply_metric_results(data: ReportData, results: dict[str, Any]):
    for metric_id, metric_result in results.items():
        if not isinstance(metric_result, dict):
            continue

        if metric_id == "total_records" or metric_id == "total":
            data.total = metric_result.get("total", data.total)

        elif metric_id == "date_range":
            period_min = metric_result.get("period_min", {})
            period_max = metric_result.get("period_max", {})
            start = period_min.get("value_as_string", "")
            end = period_max.get("value_as_string", "")
            if start or end:
                data.date_range = (start, end)

        elif metric_id == "primary_distribution":
            data.l1_dist = {item["key"]: item["count"] for item in metric_result.get("items", [])}

        elif metric_id == "secondary_distribution":
            data.l2_dist = {item["key"]: item["count"] for item in metric_result.get("items", [])}

        elif metric_id == "tertiary_distribution":
            data.l2_dist = {item["key"]: item["count"] for item in metric_result.get("items", [])}
            data.raw["_tertiary_dist"] = {
                item["key"]: item["count"] for item in metric_result.get("items", [])
            }

        elif metric_id == "primary_secondary":
            data.l2_map = metric_result.get("mapping", {})

        elif metric_id == "emotion_distribution":
            data.emotion_dist = {item["key"]: item["count"] for item in metric_result.get("items", [])}

        elif metric_id == "service_type_distribution":
            data.service_type_dist = {item["key"]: item["count"] for item in metric_result.get("items", [])}

        elif metric_id == "daily_trend":
            _apply_daily_trend(data, metric_result)

        elif metric_id == "province_distribution":
            data.provinces = _build_provinces(metric_result)

        elif metric_id == "paid_nonpaid":
            data.paid_nonpaid = _build_paid_nonpaid(metric_result)

        elif metric_id == "age_distribution":
            data.age = _build_age_data(metric_result)

        elif metric_id == "gender_distribution":
            data.gender_dist = {item["key"]: item["count"] for item in metric_result.get("items", [])}

        elif metric_id == "campaign_distribution":
            data.campaign_dist = {item["key"]: item["count"] for item in metric_result.get("items", [])}

        elif metric_id == "implicit_by_l2":
            data.implicit = _build_implicit_data(metric_result)

        elif metric_id == "monthly_comparison":
            data.monthly = _build_monthly_data(metric_result)

        elif metric_id == "refund_escalate":
            for name, value in metric_result.items():
                if name != "id" and isinstance(value, dict) and "doc_count" in value:
                    data.refund_escalate[name] = value["doc_count"]

        elif metric_id == "duration_stats":
            data.duration = _build_duration_stats(metric_result)

        elif metric_id == "ch1_warning":
            _apply_warning_events(data, metric_result)


def _apply_daily_trend(data: ReportData, result: dict[str, Any]):
    for bucket in result.get("buckets", []):
        date = bucket.get("key_as_string", "")
        count = bucket.get("doc_count", 0)
        if date:
            data.daily_counts[date] = count

            emotion_buckets = bucket.get("emotion", {}).get("buckets", [])
            negative_emotions = {"愤怒", "失望", "厌恶", "恐惧"}
            neg_count = sum(b["doc_count"] for b in emotion_buckets if b["key"] in negative_emotions)
            data.daily_negative_ratio[date] = neg_count / count if count > 0 else 0.0


def _build_provinces(result: dict[str, Any]) -> list[ProvinceData]:
    provinces = []
    for item in result.get("items", []):
        provinces.append(
            ProvinceData(
                name=item.get("key", ""),
                total=item.get("count", 0),
            )
        )
    return provinces


def _build_paid_nonpaid(result: dict[str, Any]) -> dict[str, dict]:
    totals = result.get("totals", {})
    return {
        "paid": {"total": totals.get("paid", 0)},
        "nonpaid": {"total": totals.get("nonpaid", 0)},
    }


def _build_age_data(result: dict[str, Any]) -> AgeData:
    stats = result.get("stats", {})
    buckets = result.get("buckets", [])

    bucket_dict = {}
    for b in buckets:
        key = b.get("key", "")
        bucket_dict[str(key)] = b.get("doc_count", 0)

    return AgeData(
        unknown=0,
        known=int(stats.get("count", 0)),
        buckets=bucket_dict,
    )


def _build_implicit_data(result: dict[str, Any]) -> ImplicitData:
    by_l2 = {}
    for bucket in result.get("buckets", []):
        key = bucket.get("key", "")
        has_implicit = bucket.get("has_implicit", {}).get("doc_count", 0)
        by_l2[key] = {
            "total": bucket.get("doc_count", 0),
            "has_implicit": has_implicit,
        }
    return ImplicitData(by_l2=by_l2)


def _build_monthly_data(result: dict[str, Any]) -> MonthlyData:
    months: list[str] = []
    total: dict[str, int] = {}
    complaint: dict[str, int] = {}

    for bucket in result.get("buckets", []):
        month = bucket.get("key_as_string", "")
        if month:
            months.append(month)
            total[month] = bucket.get("doc_count", 0)

    return MonthlyData(months=months, total=total, complaint=complaint)


def _build_duration_stats(result: dict[str, Any]) -> DurationStats:
    stats = result.get("stats", {})
    percentiles = result.get("percentiles", {})
    over_24h = result.get("over_24h", {})
    over_48h = result.get("over_48h", {})

    return DurationStats(
        mean_minutes=stats.get("avg", 0.0),
        median_minutes=percentiles.get("50.0", 0.0),
        p95_minutes=percentiles.get("95.0", 0.0),
        max_minutes=stats.get("max", 0.0),
        over_24h=over_24h.get("doc_count", 0),
        over_48h=over_48h.get("doc_count", 0),
    )


def _apply_warning_events(data: ReportData, result: dict[str, Any]):
    events = result.get("events", [])
    if not events:
        return

    level_map = {"red": "红色通报", "orange": "橙色通报", "yellow": "黄色预警"}
    lines = []
    for e in events:
        level = level_map.get(e.get("level", ""), e.get("level", ""))
        label = e.get("secondary_label", "")
        count = e.get("count", 0)
        time_str = e.get("trigger_time", "")[:16]
        samples = e.get("samples", [])
        sample_text = samples[0][:100] if samples else ""
        lines.append(f"- {level} | {label} | 峰值{count}条 | {time_str} | 原声: {sample_text}")

    data.warning_events = "\n".join(lines)

