from __future__ import annotations

from datetime import timedelta
import json
from terminator.logger import get_logger
from typing import Any

from terminator.config.schema import MetricDefinition
from terminator.analysis.metrics.standalone import configurable_daily_common as common

logger = get_logger()


class Module:

    module = "configurable_daily_overall"
    PARAM_KEYS = (
        "appeal_field",
        "brief_appeal_max_chars",
        "brief_summary_max_chars",
        "category_field",
        "content_field",
        "cumulative_start_date",
        "date_field",
        "end_date",
        "fetch_size",
        "group",
        "growth_negative_template",
        "growth_no_data_text",
        "growth_positive_template",
        "growth_zero_text",
        "label_aliases",
        "label_field",
        "overall_llm",
        "overall_template",
        "phone_field",
        "province_field",
        "province_growth",
        "query_end_date",
        "quote_limit",
        "quote_template",
        "quote_text_replacements",
        "report_date",
        "row_groups",
        "row_llm",
        "source_fields",
        "summary_field",
        "text_replacements",
        "window_days",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        return common.build_source_query(definition.params, context)

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = dict(definition.params)
        records = common.records_from_response(response, params)

        fetch_size = int(params.get("fetch_size", 10000))
        if len(records) >= fetch_size:
            logger.info("Overall records may be truncated (%s >= %s), using scroll API", len(records), fetch_size)
            es, index = context["es"], context["es_index"]
            query_body = self.build_query(definition, context)
            query_body.pop("__standalone__", None)
            all_hits = common.scroll_fetch_all(es, index, query_body)
            records = common.records_from_hits(all_hits, params)

        if not records:
            result = common.empty_daily_result(definition.id, params)
            result["overall_text"] = ""
            return result

        windows = common.resolve_windows(records, params, context)
        start = windows["start"]
        current = windows["current"]
        cumulative = windows["cumulative"]
        group_records: dict[str, dict[str, list[dict[str, Any]]]] = {}
        rows_by_group: dict[str, list[dict[str, Any]]] = {}

        for group in params.get("row_groups") or []:
            gid = str(group.get("id") or "")
            if not gid:
                continue
            buckets = common.group_buckets(windows, group)
            group_records[gid] = buckets
            rows_by_group[gid] = common.build_ranked_rows(group, buckets, params)

        stats = _stats(records, current, cumulative, windows["previous"], group_records, rows_by_group, params, start)
        result = common.daily_meta(definition.id, params, records, windows)
        result["overall_text"] = _overall_text(stats, {**params, "overall_llm": {}} if context.get("skip_llm") else params)
        result["stats"] = stats
        return result


def _stats(
    records: list[dict[str, Any]],
    current: list[dict[str, Any]],
    cumulative: list[dict[str, Any]],
    previous: list[dict[str, Any]],
    group_records: dict[str, dict[str, list[dict[str, Any]]]],
    rows_by_group: dict[str, list[dict[str, Any]]],
    params: dict[str, Any],
    start: Any,
) -> dict[str, Any]:
    province_field = str(params.get("province_field", "region"))
    daily_prev = len(previous)
    stats: dict[str, Any] = {
        "report_date": common.format_cn_date(start),
        "report_date_short": common.format_short_cn_date(start),
        "previous_date_short": common.format_short_cn_date(start - timedelta(days=1)),
        "earliest_date_short": common.format_short_cn_date(min(r["dt"] for r in records)),
        "daily_total": len(current),
        "daily_growth_pct": common.growth_pct(len(current), daily_prev),
        "cumulative_total": len(cumulative),
        "top_provinces": common.top_items(current, province_field, 5),
    }
    for group in params.get("row_groups") or []:
        gid = str(group.get("id") or "")
        recs = group_records.get(gid, {})
        rows = rows_by_group.get(gid, [])
        current_count = len(recs.get("current", []))
        cumulative_count = len(recs.get("cumulative", []))
        prev_count = len(recs.get("previous", []))
        stats[f"{gid}_count"] = current_count
        stats[f"{gid}_pct"] = round(current_count / len(current) * 100, 1) if current else 0.0
        stats[f"{gid}_previous_count"] = prev_count
        stats[f"{gid}_growth_pct"] = common.growth_pct(current_count, prev_count)
        stats[f"{gid}_growth_text"] = common.format_growth(stats[f"{gid}_growth_pct"], params)
        stats[f"cumulative_{gid}_count"] = cumulative_count
        stats[f"cumulative_{gid}_pct"] = round(cumulative_count / len(cumulative) * 100, 1) if cumulative else 0.0
        stats[f"{gid}_top_rows"] = rows
        stats[f"{gid}_top3_share"] = round(sum(r.get("share_of_type_pct", 0.0) for r in rows[:3]), 1)
        stats[f"{gid}_top3_provinces"] = common.top_items(recs.get("current", []), province_field, 3)
    stats["top_growth_province_text"] = common.province_growth_text(group_records, params)
    return stats


def _overall_text(stats: dict[str, Any], params: dict[str, Any]) -> str:
    llm_cfg = params.get("overall_llm") or {}
    prompt_template = llm_cfg.get("prompt")
    values = _template_values(stats, params)
    if prompt_template and common.as_bool(llm_cfg.get("enabled", True)):
        llm = common.llm_client()
        if llm:
            text = _sanitize_overall_text(
                common.strip_fence(common.timed_chat(llm, str(prompt_template).format(**values), "daily-overall")).strip(),
                stats, params,
            )
            if text:
                return text[:int(llm_cfg.get("max_chars", 2000))]
        if common.as_bool(llm_cfg.get("required", False)):
            raise RuntimeError("overall LLM enrichment is required but unavailable")
    template = params.get("overall_template") or "{report_date_short}当日{daily_total}件。"
    return _sanitize_overall_text(str(template).format(**values), stats, params)


def _sanitize_overall_text(text: str, stats: dict[str, Any], params: dict[str, Any]) -> str:
    labels = _collect_overall_labels(stats, params)
    if not labels:
        return common.sanitize(text, params)
    labels_sorted = sorted(set(labels), key=len, reverse=True)
    mapping: dict[str, str] = {}
    result = str(text or "")
    for idx, label in enumerate(labels_sorted):
        if label and label in result:
            placeholder = "\x00LBL%d\x00" % idx
            mapping[placeholder] = label
            result = result.replace(label, placeholder)
    result = common.sanitize(result, params)
    for placeholder, original in mapping.items():
        result = result.replace(placeholder, original)
    return result


def _collect_overall_labels(stats: dict[str, Any], params: dict[str, Any]) -> list[str]:
    labels: list[str] = []
    for group in params.get("row_groups") or []:
        gid = str(group.get("id") or "")
        for row in stats.get(f"{gid}_top_rows") or []:
            cat = row.get("category")
            if cat:
                labels.append(str(cat))
    return labels


def _template_values(stats: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    def _growth_with_date(pct, prev_date):
        if pct is None:
            return ""
        if pct > 0:
            return f"环比{prev_date}增长{pct:.1f}%"
        if pct < 0:
            return f"环比{prev_date}下降{abs(pct):.1f}%"
        return f"环比{prev_date}持平"

    values = dict(stats)
    prev_date = str(stats.get("previous_date_short", ""))
    cum_start = params.get("cumulative_start_date", "")
    if cum_start:
        try:
            from datetime import datetime as _dt
            ct = _dt.fromisoformat(str(cum_start)[:10])
            values["cumulative_start_text"] = f"{ct.month}月{ct.day}日"
        except (ValueError, TypeError):
            values["cumulative_start_text"] = str(cum_start)
    else:
        values["cumulative_start_text"] = ""
    values["daily_growth_text"] = _growth_with_date(stats.get("daily_growth_pct"), prev_date)
    for group in params.get("row_groups") or []:
        gid = str(group.get("id") or "")
        values[f"{gid}_label"] = group.get("label", gid)
        values[f"{gid}_top_rows_text"] = common.rows_text(stats.get(f"{gid}_top_rows") or [])
        values[f"{gid}_top3_inline_text"] = common.inline_text(stats.get(f"{gid}_top_rows") or [])
        values[f"{gid}_top3_provinces_text"] = common.items_text(stats.get(f"{gid}_top3_provinces") or [])
        values[f"{gid}_top3_share_text"] = common.concentration_text(float(stats.get(f"{gid}_top3_share") or 0.0))
        values[f"{gid}_top3_share_pct"] = float(stats.get(f"{gid}_top3_share") or 0.0)
        values[f"{gid}_growth_text"] = _growth_with_date(stats.get(f"{gid}_growth_pct"), prev_date)
    values["stats"] = json.dumps(stats, ensure_ascii=False, indent=2)
    return values

