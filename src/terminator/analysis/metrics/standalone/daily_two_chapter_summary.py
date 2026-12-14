from __future__ import annotations

from collections import Counter, defaultdict
import concurrent.futures
from datetime import datetime, timedelta
import json
from terminator.logger import get_logger
import random
import re
import time
from typing import Any

from terminator.config.schema import MetricDefinition

logger = get_logger()


class Module:

    module = "daily_two_chapter_summary"
    PARAM_KEYS = (
        "appeal_field",
        "target_value",
        "reference_value",
        "target_template",
        "focus_template",
        "quote_template",
        "quote_llm",
        "quote_prompt",
        "quote_verify_prompt",
        "quote_exclusions",
        "word_replacements",
        "start_date",
        "overall_llm_enrich",
        "target_top_n",
        "content_field",
        "date_field",
        "end_date",
        "fetch_size",
        "first_report_no_history",
        "focus_growth_threshold_pct",
        "focus_selection_mode",
        "focus_share_threshold_pct",
        "focus_top_n",
        "force_all_records_current",
        "label_aliases",
        "label_field",
        "llm_enrich",
        "llm_max_chars_per_label",
        "llm_max_samples_per_label",
        "llm_overall_max_chars",
        "llm_prompt",
        "llm_quote_min_count",
        "llm_row_description_max_chars",
        "overall_llm_prompt",
        "overall_rich_template",
        "overall_rich_text",
        "overall_template",
        "province_field",
        "province_top_n",
        "quote_limit",
        "row_llm_required",
        "category_field",
        "summary_field",
        "table_show_warning_prefix",
        "warning_orange",
        "warning_red",
        "warning_window_minutes",
        "warning_yellow",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        fetch_size = int(definition.params.get("fetch_size", 10000))
        date_field = str(definition.params.get("date_field", "timestamp"))
        end_date = definition.params.get("end_date") or context.get("query_end_date") or context.get("end_date")
        fields = [
            date_field,
            str(definition.params.get("label_field", "label")),
            str(definition.params.get("province_field", "region")),
            str(definition.params.get("appeal_field", "excerpt")),
            str(definition.params.get("summary_field", "summary")),
            str(definition.params.get("content_field", "content")),
            str(definition.params.get("category_field", "category")),
        ]
        query = {"range": {date_field: {"lt": end_date}}} if end_date else {"match_all": {}}
        return {
            "size": fetch_size,
            "query": query,
            "sort": [{date_field: {"order": "asc"}}],
            "_source": list(dict.fromkeys(fields)),
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = dict(definition.params)
        if context.get("skip_llm"):
            params.update(llm_enrich=False, overall_llm_enrich=False, quote_llm=False)
        date_field = str(params.get("date_field", "timestamp"))
        label_field = str(params.get("label_field", "label"))
        label_aliases = params.get("label_aliases", {}) or {}

        records = []
        for hit in response.get("hits", {}).get("hits", []):
            source = hit.get("_source", {})
            dt = _parse_dt(source.get(date_field))
            label = _first_value(source.get(label_field))
            if not dt or not label:
                continue
            label = label_aliases.get(label, label)
            records.append({"dt": dt, "label": _sanitize_banned_words(label, params), "source": source})

        start, end = _resolve_window(records, params, context)
        if not start:
            return _empty_result(definition.id, params)

        force_all = _as_bool(params.get("force_all_records_current", False))
        first_report = _as_bool(params.get("first_report_no_history", False))

        if force_all:
            current = records
            previous = []
            cumulative = []
        else:
            duration = (end or start + timedelta(days=1)) - start
            prev_start = start - duration
            current = [r for r in records if r["dt"] >= start and r["dt"] < end]
            previous = [r for r in records if r["dt"] >= prev_start and r["dt"] < start]
            cumulative = [r for r in records if r["dt"] < prev_start]

        earliest_dt = min((r["dt"] for r in records if r.get("dt")), default=start)
        is_first_report = first_report or (start.date() == earliest_dt.date())

        current_counts = Counter(r["label"] for r in current)
        previous_counts = Counter(r["label"] for r in previous)
        cumulative_records = cumulative + previous + current
        if force_all or is_first_report:
            cumulative_counts = Counter(r["label"] for r in current)
        else:
            cumulative_counts = Counter(r["label"] for r in cumulative_records)
        total = sum(current_counts.values())
        previous_total = len(previous) if not is_first_report else 0
        growth = _growth(total, previous_total) if not is_first_report else None

        category_field = str(params.get("category_field", "category"))

        def _classify_records(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            targets: list[dict[str, Any]] = []
            references: list[dict[str, Any]] = []
            for rec in records:
                st = str((rec.get("source") or {}).get(category_field) or "").strip()
                if st == str(params.get("target_value", "target")):
                    targets.append(rec)
                elif st == str(params.get("reference_value", "reference")):
                    references.append(rec)
            return targets, references

        target_current, reference_current = _classify_records(current)
        target_current_counts = Counter(r["label"] for r in target_current)
        reference_current_counts = Counter(r["label"] for r in reference_current)

        if force_all or is_first_report:
            target_cumulative = target_current
            reference_cumulative = reference_current
            target_cumulative_counts = target_current_counts
            reference_cumulative_counts = reference_current_counts
            target_previous_counts = Counter()
            reference_previous_counts = Counter()
        else:
            target_previous, reference_previous = _classify_records(previous)
            target_previous_counts = Counter(r["label"] for r in target_previous)
            reference_previous_counts = Counter(r["label"] for r in reference_previous)
            target_cumulative, reference_cumulative = _classify_records(cumulative_records)
            target_cumulative_counts = Counter(r["label"] for r in target_cumulative)
            reference_cumulative_counts = Counter(r["label"] for r in reference_cumulative)

        warning_levels = {}
        for label, _ in reference_current_counts.most_common():
            level = _compute_window_warning(reference_current, label, params)
            if level:
                warning_levels[label] = level

        target_llm_samples: dict[str, list[dict[str, str]]] = {}
        for rec in target_current:
            label = rec["label"]
            sample = _compact_sample(rec["source"], params)
            if not sample:
                continue
            if label not in target_llm_samples:
                target_llm_samples[label] = []
            target_llm_samples[label].append(sample)

        reference_llm_samples: dict[str, list[dict[str, str]]] = {}
        for rec in reference_current:
            label = rec["label"]
            sample = _compact_sample(rec["source"], params)
            if not sample:
                continue
            if label not in reference_llm_samples:
                reference_llm_samples[label] = []
            reference_llm_samples[label].append(sample)

        target_total = sum(target_current_counts.values())
        target_rows = _build_rows(
            labels=[label for label, _ in target_current_counts.most_common()],
            current=target_current,
            current_counts=target_current_counts,
            previous_counts=target_previous_counts,
            cumulative_counts=target_cumulative_counts,
            total=target_total,
            params=params,
            max_rows=int(params.get("target_top_n", 3)),
            row_type="target",
            type_total=target_total,
        )

        reference_total = sum(reference_current_counts.values())
        share_threshold = float(params.get("focus_share_threshold_pct", 30))
        growth_threshold = float(params.get("focus_growth_threshold_pct", 30))
        focus_top_n = int(params.get("focus_top_n", 5))
        selection_mode = str(params.get("focus_selection_mode", "threshold")).strip().lower()
        if selection_mode in {"top_n", "top", "rank"}:
            other_labels = [label for label, _ in reference_current_counts.most_common(focus_top_n)]
        else:
            other_labels = []
            for label, count in reference_current_counts.most_common():
                share_of_all = count / total * 100 if total else 0.0
                share_of_type = count / reference_total * 100 if reference_total else 0.0
                prev = reference_previous_counts.get(label, 0)
                label_growth = _growth(count, prev)
                has_warning = label in warning_levels
                if (share_of_all >= share_threshold or
                        share_of_type >= share_threshold or
                        (label_growth is not None and label_growth >= growth_threshold) or
                        has_warning):
                    other_labels.append(label)
            if not other_labels:
                other_labels = [label for label, _ in reference_current_counts.most_common(focus_top_n)]

        focus_rows = _build_rows(
            labels=other_labels,
            current=reference_current,
            current_counts=reference_current_counts,
            previous_counts=reference_previous_counts,
            cumulative_counts=reference_cumulative_counts,
            total=reference_total,
            params=params,
            max_rows=int(params.get("focus_top_n", 5)),
            row_type="focus",
            warning_levels=warning_levels,
            type_total=reference_total,
        )

        llm_status = {
            "overall_attempted": False,
            "overall_applied": False,
            "rows_attempted": False,
            "rows_applied_count": 0,
            "quotes_selected_by_llm_count": 0,
        }
        if _as_bool(params.get("llm_enrich", False)):
            target_status = _enrich_rows_with_llm(
                target_rows,
                target_llm_samples,
                warning_levels,
                target_total,
                params,
            )
            reference_status = _enrich_rows_with_llm(
                focus_rows,
                reference_llm_samples,
                warning_levels,
                reference_total,
                params,
            )
            llm_status["rows_attempted"] = target_status.get("rows_attempted", False) or reference_status.get("rows_attempted", False)
            llm_status["rows_applied_count"] = target_status.get("rows_applied_count", 0) + reference_status.get("rows_applied_count", 0)
            llm_status["quotes_selected_by_llm_count"] = target_status.get("quotes_selected_by_llm_count", 0) + reference_status.get("quotes_selected_by_llm_count", 0)

        province_text = _top_provinces(current, params)
        top_text = "、".join(_short_label(label, params) for label, _ in current_counts.most_common(3))
        issue_chain = "、".join(_short_label(label, params) for label, _ in current_counts.most_common(5))
        params["_report_date_cn"] = _format_cn_date(start)

        overall_records = current
        target_overall_records, reference_overall_records = _classify_records(overall_records)
        reference_overall = len(reference_overall_records)
        target_overall = len(target_overall_records)
        reference_overall_counts = Counter(r["label"] for r in reference_overall_records)
        target_overall_counts = Counter(r["label"] for r in target_overall_records)
        province_field = str(params.get("province_field", "region"))
        province_counts = Counter(_first_value(r["source"].get(province_field)) for r in overall_records)
        province_counts.pop("", None)
        label_counts_overall = Counter(r["label"] for r in overall_records)

        previous_date = _format_cn_date(start - timedelta(days=1))
        province_label_counts = _province_label_counts(overall_records, province_field)
        earliest_dt = min((r["dt"] for r in records if r.get("dt")), default=start)

        target_label_shares = []
        for label, count in target_overall_counts.most_common(3):
            share = round(count / target_overall * 100, 1) if target_overall else 0
            target_label_shares.append({"name": _short_label(label, params), "count": count, "share": share})
        target_province_counts = Counter(_first_value(r["source"].get(province_field)) for r in target_overall_records)
        target_province_counts.pop("", None)
        target_top3_provinces = [{"name": name, "count": count} for name, count in target_province_counts.most_common(3)]

        reference_label_shares = []
        for label, count in reference_overall_counts.most_common(3):
            share = round(count / reference_overall * 100, 1) if reference_overall else 0
            reference_label_shares.append({"name": _short_label(label, params), "count": count, "share": share})
        reference_province_counts = Counter(_first_value(r["source"].get(province_field)) for r in reference_overall_records)
        reference_province_counts.pop("", None)
        reference_top3_provinces = [{"name": name, "count": count} for name, count in reference_province_counts.most_common(3)]

        _, reference_prev_records = _classify_records(previous)
        reference_prev_prov_counts = Counter(_first_value(r["source"].get(province_field)) for r in reference_prev_records)
        reference_prev_prov_counts.pop("", None)
        province_growth_entries = []
        for prov, curr_cnt in reference_province_counts.most_common():
            prev_cnt = reference_prev_prov_counts.get(prov, 0)
            growth_abs = curr_cnt - prev_cnt
            province_growth_entries.append((prov, curr_cnt, prev_cnt, growth_abs))
        province_growth_entries.sort(key=lambda x: x[3], reverse=True)
        top_growth_parts = []
        for prov, curr_cnt, prev_cnt, growth_abs in province_growth_entries[:3]:
            if growth_abs > 0:
                top_growth_parts.append("%s（+%s）" % (prov, growth_abs))
        top_growth_province_text = " ".join(top_growth_parts) if top_growth_parts else ""

        overall_stats = {
            "report_date": _format_cn_date(start),
            "previous_date": previous_date,
            "earliest_date": _format_cn_date(earliest_dt),
            "earliest_date_short": _format_short_cn_date(earliest_dt),
            "cumulative_total": len(cumulative_records),
            "cumulative_target_count": len(target_cumulative),
            "cumulative_reference_count": len(reference_cumulative),
            "cumulative_target_pct": round(len(target_cumulative) / len(cumulative_records) * 100, 1) if cumulative_records else 0.0,
            "cumulative_reference_pct": round(len(reference_cumulative) / len(cumulative_records) * 100, 1) if cumulative_records else 0.0,
            "daily_total": len(current),
            "previous_total": len(previous),
            "daily_growth_pct": growth,
            "reference_count": reference_overall,
            "reference_pct": round(reference_overall / len(overall_records) * 100, 1) if overall_records else 0.0,
            "target_count": target_overall,
            "target_pct": round(target_overall / len(overall_records) * 100, 1) if overall_records else 0.0,
            "top_provinces": [{"name": name, "count": count} for name, count in province_counts.most_common(5)],
            "top_province_labels": _top_province_labels(province_counts, province_label_counts, params),
            "top_labels": [{"name": _short_label(name, params), "count": count} for name, count in label_counts_overall.most_common(5)],
            "top_reference_labels": _rows_as_label_counts(focus_rows, params),
            "top_target_labels": _rows_as_label_counts(target_rows, params),
            "top_focus_rows": _overall_top_rows_for_llm(focus_rows, int(params.get("focus_top_n", 5)), params),
            "top_target_rows": _overall_top_rows_for_llm(target_rows, int(params.get("target_top_n", 3)), params),
            "top_growth_province_text": top_growth_province_text,
            "target_label_shares": target_label_shares,
            "target_top3_provinces": target_top3_provinces,
            "reference_label_shares": reference_label_shares,
            "reference_top3_provinces": reference_top3_provinces,
            "target_top3_share": round(sum(item["share"] for item in target_label_shares), 1),
            "reference_top3_share": round(sum(item["share"] for item in reference_label_shares), 1),
        }

        overall_stats.update(
            target_value=params.get("target_value", "target"),
            reference_value=params.get("reference_value", "reference"),
        )
        if _as_bool(params.get("overall_llm_enrich", False)):
            llm_status["overall_attempted"] = True
            overall_text = _enrich_overall_with_llm(overall_stats, params)
            llm_status["overall_applied"] = True
        else:
            overall_text = _format_overall(total, growth, top_text, province_text, issue_chain, params, overall_stats)

        return {
            "id": definition.id,
            "daily_total": int(total),
            "previous_total": int(previous_total),
            "daily_growth_pct": growth,
            "start_date": start.date().isoformat(),
            "end_date": end.date().isoformat() if end else "",
            "report_date": start.date().isoformat(),
            "report_date_cn": _format_cn_date(start),
            "overall_text": overall_text,
            "target_rows": target_rows,
            "focus_rows": focus_rows,
            "llm_status": llm_status,
            "params": params,
            "is_first_report": is_first_report,
        }


def _build_rows(
    labels: list[str],
    current: list[dict[str, Any]],
    current_counts: Counter,
    previous_counts: Counter,
    cumulative_counts: Counter,
    total: int,
    params: dict[str, Any],
    max_rows: int,
    row_type: str,
    warning_levels: dict[str, str] | None = None,
    type_total: int = 0,
) -> list[dict[str, Any]]:
    rows = []
    effective_type_total = type_total if type_total else total
    target_labels = labels[:max_rows]

    label_records_map = {label: [r for r in current if r["label"] == label] for label in target_labels}

    quotes_by_label: dict[str, list[str]] = {}
    if target_labels:
        max_workers = min(len(target_labels), 5)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_label = {
                executor.submit(_quote_summaries, label_records_map[label], params, label): label
                for label in target_labels
            }
            for future in concurrent.futures.as_completed(future_to_label):
                label = future_to_label[future]
                try:
                    quotes_by_label[label] = future.result(timeout=90)
                except Exception as exc:
                    logger.warning("Quote selection failed for label '%s': %s", label, exc)
                    quotes_by_label[label] = []

    for label in target_labels:
        cur = int(current_counts.get(label, 0))
        prev = int(previous_counts.get(label, 0))
        growth = _growth(cur, prev)
        warning_level = (warning_levels or {}).get(label)
        description = _describe(label, cur, prev, growth, total, params, row_type, warning_level)
        rows.append({
            "category": _sanitize_banned_words(label),
            "description": _sanitize_banned_words(description, params),
            "cumulative_count": int(cumulative_counts.get(label, 0)),
            "current_count": cur,
            "growth_pct": growth,
            "growth_text": _format_growth_value(growth),
            "share_pct": round(cur / total * 100, 1) if total else 0.0,
            "share_of_type_pct": round(cur / effective_type_total * 100, 1) if effective_type_total else 0.0,
            "quotes": [_sanitize_banned_words(q) for q in quotes_by_label.get(label, [])],
            "row_type": row_type,
        })
    return rows


def _describe(label: str, cur: int, prev: int, growth: float | None, total: int, params: dict[str, Any], row_type: str, warning_level: str | None = None) -> str:
    label_text = _short_label(label, params)
    template = str(params.get(f"{row_type}_template") or "{label}共{count}条。")
    base = template.format(label=label_text, count=cur, previous=prev, total=total)
    show_warning_prefix = _as_bool(params.get("table_show_warning_prefix", True))
    if show_warning_prefix and growth is not None and growth >= float(params.get("focus_growth_threshold_pct", 30)):
        return '<span style="color:red">红色预警：</span>%s（前一日%d件→当日%d件，环比+%.1f%%，超过预警阈值。）' % (
            base,
            prev,
            cur,
            growth,
        )
    if show_warning_prefix and row_type == "focus" and warning_level:
        prefix_map = {
            "red": '<span style="color:red">红色通报：</span>',
            "orange": '<span style="color:orange">橙色通报：</span>',
            "yellow": '<span style="color:#B8860B">黄色预警：</span>',
        }
        prefix = prefix_map.get(warning_level, "")
        if growth is not None:
            return '%s%s（前一日%d件→当日%d件，环比+%.1f%%，触发预警。）' % (
                prefix, base, prev, cur, growth,
            )
        return prefix + base
    return base


def _format_overall(
    total: int,
    growth: float | None,
    top_text: str,
    province_text: str,
    issue_chain: str,
    params: dict[str, Any],
    stats: dict[str, Any] | None = None,
) -> str:
    key = "overall_rich_template" if _as_bool(params.get("overall_rich_text", False)) else "overall_template"
    template = str(params.get(key) or "{report_date_cn}共{total}条，主要类别为{top_text}。")
    values = dict(stats or {})
    values.update(
        total=total, growth_text=_format_growth_sentence(growth), top_text=top_text or "暂无数据",
        province_text=province_text, issue_chain=issue_chain, report_date_cn=params.get("_report_date_cn", ""),
    )
    return template.format(**values)


def _timed_chat(llm, prompt: str, tag: str) -> str:
    t0 = time.time()
    try:
        resp = llm.chat(prompt)
        return resp
    finally:
        logger.info("[LLM] %s cost %.2fs", tag, time.time() - t0)


def _quote_summaries(records: list[dict[str, Any]], params: dict[str, Any], label: str = "") -> list[str]:
    limit = int(params.get("quote_limit", 3))
    field = str(params.get("summary_field", "summary"))
    if limit <= 0:
        return []
    candidates = []
    seen = set()
    for rec in records:
        source = rec.get("source") or {}
        text = str(source.get(field) or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        sample = _compact_sample(source, params)
        full_text = _format_quote(sample, params)
        candidates.append(full_text)

    max_candidates = int(params.get("llm_max_samples_per_label", 20))
    if len(candidates) > max_candidates:
        candidates = candidates[:max_candidates]

    if len(candidates) <= limit or not _as_bool(params.get("quote_llm", False)):
        return candidates[:limit]

    selected = _llm_select_quotes(candidates, limit, params, label)
    return selected


def _llm_select_quotes(candidates: list[str], limit: int, params: dict[str, Any], label: str = "") -> list[str]:
    from terminator.config.settings import get_settings
    from terminator.llm_client import OpenAICompatibleClient

    settings = get_settings()
    llm = OpenAICompatibleClient(settings)

    numbered_list = "\n".join(f"{i+1}. {q}" for i, q in enumerate(candidates))

    template = params.get("quote_prompt") or "从下列记录中选出最多 {limit} 条有代表性的原文，只返回逗号分隔的编号。\n{candidates}"
    prompt = template.format(limit=limit, candidates=numbered_list, label=label)

    try:
        response = _timed_chat(llm, prompt, f"quote-select[{label or 'unknown'}]")
        import re
        indices = re.findall(r'\d+', response)
        selected = []
        seen_indices = set()
        for idx_str in indices:
            idx = int(idx_str) - 1
            if 0 <= idx < len(candidates) and idx not in seen_indices:
                seen_indices.add(idx)
                selected.append(candidates[idx])
                if len(selected) >= limit:
                    break

        if label and selected:
            selected = _verify_quotes_match_label(selected, label, llm, params)

        return selected
    except Exception as exc:
        logger.warning("LLM quote selection failed: %s", exc)
        return []


def _verify_quotes_match_label(selected: list[str], label: str, llm, params: dict) -> list[str]:
    numbered = "\n".join(f"{i}. {q}" for i, q in enumerate(selected, 1))
    exclusion = (params.get("quote_exclusions") or {}).get(label, "")
    template = params.get("quote_verify_prompt") or (
        "仅返回与类别 {label} 直接相关的记录编号，以逗号分隔；没有匹配项返回0。{exclusion}\n{candidates}"
    )
    prompt = template.format(label=label, candidates=numbered, exclusion=exclusion)
    response = _timed_chat(llm, prompt, f"quote-verify[{label}]")
    indices = {int(n) for n in re.findall(r"[0-9]+", response)}
    return [value for i, value in enumerate(selected, 1) if i in indices]


def _top_provinces(records: list[dict[str, Any]], params: dict[str, Any]) -> str:
    field = str(params.get("province_field", "region"))
    size = int(params.get("province_top_n", 4))
    counts = Counter(_first_value(rec["source"].get(field)) for rec in records)
    counts.pop("", None)
    return "、".join(label for label, _ in counts.most_common(size))


def _province_label_counts(records: list[dict[str, Any]], province_field: str) -> dict[str, Counter]:
    result: dict[str, Counter] = defaultdict(Counter)
    for rec in records:
        province = _first_value(rec["source"].get(province_field))
        label = str(rec.get("label") or "").strip()
        if province and label:
            result[province][label] += 1
    return result


def _top_province_labels(province_counts: Counter, province_label_counts: dict[str, Counter], params: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for province, count in province_counts.most_common(2):
        labels = province_label_counts.get(province) or Counter()
        label, label_count = labels.most_common(1)[0] if labels else ("", 0)
        result.append({
            "province": province,
            "count": count,
            "label": _short_label(label, params),
            "label_count": label_count,
        })
    return result


def _rows_as_label_counts(rows: list[dict[str, Any]], params: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("category") or "").strip()
        if name:
            result.append({"name": _short_label(name, params), "count": int(row.get("current_count") or 0)})
    return result


def _short_label(label: str, params: dict[str, Any]) -> str:
    mapping = params.get("label_aliases") or {}
    result = str(mapping.get(label, label))
    for sep in ("-", "—"):
        if sep in result:
            parts = result.split(sep)
            if len(parts) >= 2:
                result = sep.join(parts[1:]).strip()
                break
    return result


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def _resolve_window(records: list[dict[str, Any]], params: dict[str, Any], context: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    start_text = params.get("start_date") or context.get("start_date")
    end_text = params.get("end_date") or context.get("end_date")
    if start_text:
        start = datetime.fromisoformat(str(start_text))
        end = datetime.fromisoformat(str(end_text)) if end_text else start + timedelta(days=1)
        return start, end
    if not records:
        return None, None
    latest = max(r["dt"] for r in records)
    start = datetime(latest.year, latest.month, latest.day)
    return start, start + timedelta(days=1)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _first_value(value: Any) -> str:
    if isinstance(value, list):
        return str(value[0]).strip() if value else ""
    if value is None:
        return ""
    return str(value).strip()


def _growth(cur: int, prev: int) -> float | None:
    if prev > 0:
        return round((cur - prev) / prev * 100, 1)
    return None


def _format_growth_value(value: float | None) -> str:
    if value is None:
        return "/"
    if value >= 0:
        return "+%.1f%%" % value
    return "-%.1f%%" % abs(value)


def _format_growth_sentence(value: float | None) -> str:
    if value is None:
        return "/"
    if value >= 0:
        return "环比+%.1f%%" % value
    return "环比-%.1f%%" % abs(value)


def _format_cn_date(value: datetime) -> str:
    return "%d年%d月%d日" % (value.year, value.month, value.day)


def _format_short_cn_date(value: datetime) -> str:
    return "%d月%d日" % (value.month, value.day)


def _compute_window_warning(records: list[dict[str, Any]], label: str, params: dict[str, Any]) -> str | None:
    window_minutes = int(params.get("warning_window_minutes", 30))
    yellow = int(params.get("warning_yellow", 10))
    orange = int(params.get("warning_orange", 15))
    red = int(params.get("warning_red", 20))

    label_records = sorted([r for r in records if r["label"] == label], key=lambda r: r["dt"])
    if not label_records:
        return None

    max_level = None
    left = 0
    for right in range(len(label_records)):
        window_start = label_records[right]["dt"] - timedelta(minutes=window_minutes)
        while left <= right and label_records[left]["dt"] < window_start:
            left += 1
        count = right - left + 1

        if count >= red:
            return "red"
        elif count >= orange:
            max_level = "orange"
        elif count >= yellow and max_level is None:
            max_level = "yellow"

    return max_level


def _compact_sample(source: dict[str, Any], params: dict) -> dict[str, str]:
    text = str(source.get(params.get("summary_field", "summary")) or "").strip()
    if not text:
        return {}
    region = _first_value(source.get(params.get("province_field", "region")))
    return {"summary": _sanitize_banned_words(text[:300], params), "region": region}


def _format_quote(sample: dict, params: dict) -> str:
    return str(params.get("quote_template") or "{summary}").format(**sample)[:220]


_LOCKED_ROW_FIELDS = (
    "category",
    "cumulative_count",
    "current_count",
    "growth_pct",
    "growth_text",
    "share_pct",
    "share_of_type_pct",
    "row_type",
)


def _row_lock_snapshot(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{field: row.get(field) for field in _LOCKED_ROW_FIELDS} for row in rows]


def _restore_locked_row_fields(rows: list[dict[str, Any]], snapshot: list[dict[str, Any]]) -> None:
    for row, locked in zip(rows, snapshot):
        for field, value in locked.items():
            row[field] = value


def _validate_llm_quotes(
    quotes: Any,
    available_summaries: list[str],
    max_quotes: int = 3,
    min_quotes: int = 1,
    required: bool = False,
) -> list[str]:
    validated = []
    sanitized_map = {_sanitize_banned_words(s): s for s in available_summaries}
    sanitized_summaries = list(sanitized_map.keys())
    if isinstance(quotes, list):
        for quote in quotes:
            quote_text = str(quote or "").strip()
            if not quote_text:
                continue
            sanitized_quote = _sanitize_banned_words(quote_text)
            for sanitized_original, original in zip(sanitized_summaries, sanitized_map.values()):
                if sanitized_quote == sanitized_original or sanitized_quote in sanitized_original or sanitized_original in sanitized_quote:
                    cleaned = _sanitize_banned_words(original)
                    if cleaned not in validated:
                        validated.append(cleaned)
                    break
            if len(validated) >= max_quotes:
                break
    if len(validated) >= min_quotes:
        return validated[:max_quotes]
    if required:
        return []
    return [_sanitize_banned_words(s) for s in available_summaries[:max_quotes]]


def _strip_html_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text).strip()


def _sanitize_banned_words(text: str, params: dict | None = None) -> str:
    value = str(text or "")
    for source, target in ((params or {}).get("word_replacements") or {}).items():
        if source:
            value = value.replace(str(source), str(target))
    return value


def _overall_top_rows_for_llm(rows: list[dict[str, Any]], limit: int, params: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        category = str(row.get("category") or "").strip()
        if not category:
            continue
        result.append({
            "category": category,
            "category_display": _short_label(category, params),
            "description": str(row.get("description") or "").strip(),
            "current_count": int(row.get("current_count") or 0),
            "cumulative_count": int(row.get("cumulative_count") or 0),
            "growth_text": str(row.get("growth_text") or "").strip(),
            "share_pct": row.get("share_pct") or 0,
        })
    return result


def _validate_overall_text(text: str, stats: dict[str, Any]) -> bool:
    value = str(text or "").strip()
    if not value:
        return False
    total_number = stats.get("daily_total")
    if total_number is not None and not re.search(rf"(?<!\d){total_number}(?!\d)", value):
        return False
    for key in ("reference_count", "target_count"):
        number = stats.get(key)
        if number is not None and not re.search(rf"(?<!\d){number}(?!\d)", value):
            return False
    top_rows = (stats.get("top_focus_rows") or [])[:3] + (stats.get("top_target_rows") or [])[:2]
    names = [str(row.get("category_display") or row.get("category") or "").strip() for row in top_rows if isinstance(row, dict)]
    if names and not any(_name_in_text(name, value) for name in names if name):
        return False
    return True


def _name_in_text(name: str, text: str, min_len: int = 4) -> bool:
    if name in text:
        return True
    for sep in ("-", "—", "/"):
        if sep in name:
            for segment in name.split(sep):
                segment = segment.strip()
                if len(segment) >= min_len and segment in text:
                    return True
    for i in range(len(name) - min_len + 1):
        if name[i:i + min_len] in text:
            return True
    return False


def _enrich_rows_with_llm(
    rows: list[dict[str, Any]],
    llm_samples: dict[str, list[dict[str, str]]],
    warning_levels: dict[str, str],
    reference_total: int,
    params: dict[str, Any],
) -> dict[str, Any]:
    status = {
        "rows_attempted": bool(rows),
        "rows_applied_count": 0,
        "quotes_selected_by_llm_count": 0,
    }
    if not rows:
        return status

    from terminator.config.settings import get_settings
    from terminator.llm_client import OpenAICompatibleClient

    row_required = _as_bool(params.get("row_llm_required", False))
    quote_min = int(params.get("llm_quote_min_count", 1))
    quote_limit = int(params.get("quote_limit", 3))
    description_limit = int(params.get("llm_row_description_max_chars", 300))

    settings = get_settings()
    llm = OpenAICompatibleClient(settings)

    max_samples = int(params.get("llm_max_samples_per_label", 10))
    max_chars = int(params.get("llm_max_chars_per_label", 1500))
    prefix_map = {
        "red": '<span style="color:red">红色通报：</span>',
        "orange": '<span style="color:orange">橙色通报：</span>',
        "yellow": '<span style="color:#B8860B">黄色预警：</span>',
    }

    def _enrich_single(row: dict[str, Any]) -> dict[str, Any] | None:
        label = row.get("category", "")
        all_samples = llm_samples.get(label, [])
        if len(all_samples) > max_samples:
            samples = random.sample(all_samples, max_samples)
        else:
            samples = all_samples
        sanitized_samples = []
        for sample in samples:
            sanitized = dict(sample)
            sanitized["summary"] = _sanitize_banned_words(str(sample.get("summary") or "").strip())
            sanitized_samples.append(sanitized)
        sample_text = json.dumps(sanitized_samples, ensure_ascii=False, indent=2)
        available_summaries = []
        summary_to_quote: dict[str, str] = {}
        for sample in sanitized_samples:
            summary = str(sample.get("summary") or "").strip()
            if summary and summary not in available_summaries:
                available_summaries.append(summary)
                summary_to_quote[summary] = _format_quote(sample, params)

        count = row.get("current_count", 0)
        share_of_type = count / reference_total * 100 if reference_total else 0.0
        share_threshold = float(params.get("focus_share_threshold_pct", 30))
        warning_level = warning_levels.get(label)
        payload = {
            "label": label,
            "count": count,
            "warning_level": warning_level or "",
            "is_warning_triggered": bool(warning_level),
            "share_of_type": round(share_of_type, 1),
            "is_share_triggered": share_of_type >= share_threshold,
            "samples": sample_text[:max_chars],
        }
        row_type = row.get("row_type", "")
        row_type_cn = params.get("target_value", "target") if row_type == "target" else params.get("reference_value", "reference")
        prompt = str(params.get("llm_prompt") or _default_llm_prompt()).format(
            payload=json.dumps(payload, ensure_ascii=False, indent=2),
            label=label,
            count=count,
            row_type=row_type_cn,
            warning_level=warning_level or "",
            share_of_type=round(share_of_type, 1),
        )
        try:
            response = _timed_chat(llm, prompt, f"row-enrich[{label}]")
            enriched = _parse_llm_response(response)
            if not enriched:
                return None
            result = enriched[0]
            validated_summaries = _validate_llm_quotes(
                result.get("quotes"),
                available_summaries,
                max_quotes=quote_limit,
                min_quotes=quote_min,
                required=row_required,
            )
            result["quotes"] = [summary_to_quote.get(s, s) for s in validated_summaries]
            return result
        except Exception as exc:
            logger.warning("LLM enrichment for label '%s' failed: %s", label, exc)
        return None

    snapshot = _row_lock_snapshot(rows)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(rows), 5)) as executor:
            futures = {executor.submit(_enrich_single, row): row for row in rows}
            for future in concurrent.futures.as_completed(futures):
                row = futures[future]
                try:
                    enriched_row = future.result(timeout=90)
                except concurrent.futures.TimeoutError:
                    logger.warning("LLM enrichment for label '%s' timed out", row.get("category", ""))
                    if row_required:
                        raise RuntimeError("row LLM enrichment timed out for %s" % row.get("category", ""))
                    continue
                except Exception as exc:
                    logger.warning("LLM enrichment for label '%s' failed: %s", row.get("category", ""), exc)
                    if row_required:
                        raise
                    continue

                if not enriched_row:
                    if row_required:
                        raise RuntimeError("row LLM enrichment returned no usable result for %s" % row.get("category", ""))
                    continue

                label = str(row.get("category", "")).strip()
                description = _sanitize_banned_words(_strip_html_tags(str(enriched_row.get("description", "")).strip()), params)
                if row_required and not description:
                    raise RuntimeError("row LLM description is required for %s" % label)

                applied = False
                if description:
                    show_warning_prefix = _as_bool(params.get("table_show_warning_prefix", True))
                    if show_warning_prefix and row.get("row_type") == "focus":
                        warning_level = warning_levels.get(label)
                        count = row.get("current_count", 0)
                        share_of_type = count / reference_total * 100 if reference_total else 0.0
                        share_threshold = float(params.get("focus_share_threshold_pct", 30))
                        if warning_level or share_of_type >= share_threshold:
                            prefix = ""
                            if warning_level:
                                prefix += prefix_map.get(warning_level, "")
                            if share_of_type >= share_threshold:
                                prefix += "组内占比%.1f%%：" % share_of_type
                            if prefix:
                                description = prefix + description
                    row["description"] = description[:description_limit]
                    applied = True
                if enriched_row.get("quotes"):
                    row["quotes"] = enriched_row["quotes"]
                    status["quotes_selected_by_llm_count"] += len(enriched_row["quotes"])
                if applied:
                    status["rows_applied_count"] += 1
    finally:
        _restore_locked_row_fields(rows, snapshot)

    if row_required and status["rows_applied_count"] < len(rows):
        raise RuntimeError("row LLM enrichment is required for all rows, applied %d/%d" % (status["rows_applied_count"], len(rows)))
    return status


def _default_llm_prompt() -> str:
    return (
        "按样本归纳 {row_type} 中的 {label}。只返回 JSON 数组，每项包含 label、description 和 quotes。"
        "quotes 必须逐字摘取原文，保留统计值，不推测原因。\n{payload}"
    )


def _parse_llm_response(text: str) -> list[dict[str, Any]]:
    raw = text.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw)
    if match:
        raw = match.group(1).strip()
    else:
        match = re.search(r"\[\s*\{[\s\S]*?\}\s*\]", raw)
        if match:
            raw = match.group(0)
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)]
        if isinstance(data, dict):
            return [data]
        return []
    except (json.JSONDecodeError, ValueError):
        logger.warning("Failed to parse LLM response as JSON: %s", raw[:200])
        return []


def _enrich_overall_with_llm(stats: dict[str, Any], params: dict[str, Any]) -> str:
    reference_count = int(stats.get("reference_count") or 0)
    target_count = int(stats.get("target_count") or 0)

    target_label_shares = stats.get("target_label_shares") or []
    target_label_shares_text = "、".join(
        "%s（%d，占比%s%%）" % (item["name"], item["count"], item["share"])
        for item in target_label_shares
    ) if target_label_shares else "/"

    target_top3_provinces = stats.get("target_top3_provinces") or []
    target_top3_provinces_text = "、".join(
        "%s（%d）" % (item["name"], item["count"])
        for item in target_top3_provinces
    ) if target_top3_provinces else "/"

    reference_label_shares = stats.get("reference_label_shares") or []
    reference_label_shares_text = "、".join(
        "%s（%d，占比%s%%）" % (item["name"], item["count"], item["share"])
        for item in reference_label_shares
    ) if reference_label_shares else "/"

    reference_top3_provinces = stats.get("reference_top3_provinces") or []
    reference_top3_provinces_text = "、".join(
        "%s（%d）" % (item["name"], item["count"])
        for item in reference_top3_provinces
    ) if reference_top3_provinces else "/"

    prompt = str(params.get("overall_llm_prompt") or _default_overall_llm_prompt()).format(
        stats=json.dumps(stats, ensure_ascii=False, indent=2),
        report_date=stats.get("report_date", ""),
        daily_total=stats.get("daily_total", 0),
        reference_count=reference_count,
        reference_pct=stats.get("reference_pct", 0),
        target_count=target_count,
        target_pct=stats.get("target_pct", 0),
        cumulative_total=stats.get("cumulative_total", 0),
        cumulative_target_count=stats.get("cumulative_target_count", 0),
        cumulative_target_pct=stats.get("cumulative_target_pct", 0),
        cumulative_reference_count=stats.get("cumulative_reference_count", 0),
        cumulative_reference_pct=stats.get("cumulative_reference_pct", 0),
        earliest_date=stats.get("earliest_date", ""),
        earliest_date_short=stats.get("earliest_date_short", ""),
        target_label_shares_text=target_label_shares_text,
        target_top3_provinces_text=target_top3_provinces_text,
        reference_label_shares_text=reference_label_shares_text,
        reference_top3_provinces_text=reference_top3_provinces_text,
        target_top3_share=stats.get("target_top3_share", 0),
        reference_top3_share=stats.get("reference_top3_share", 0),
        top_growth_province_text=stats.get("top_growth_province_text", ""),
    )
    from terminator.config.settings import get_settings
    from terminator.llm_client import OpenAICompatibleClient
    llm = OpenAICompatibleClient(get_settings())
    if not llm.is_available:
        raise RuntimeError("LLM is not available, overall summary cannot be generated")
    response = _timed_chat(llm, prompt, "overall-summary")
    text = response.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:\w+)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()
    text = text[:int(params.get("llm_overall_max_chars", 800))]
    text = _sanitize_banned_words(text, params)
    text = text.replace('\\"', '"')
    if not _validate_overall_text(text, stats):
        raise RuntimeError("Overall LLM text failed validation: %s" % text[:200])
    return text


def _default_overall_llm_prompt() -> str:
    return (
        "根据下列统计写一段整体情况摘要。给出本期总数、两组各自数量及至少一个主要类别，保持原名和原始数字。"
        "不要补写原因、建议或未提供的数据。\n{stats}"
    )


def _empty_result(metric_id: str, params: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": metric_id,
        "daily_total": 0,
        "previous_total": 0,
        "daily_growth_pct": None,
        "start_date": "",
        "end_date": "",
        "report_date": "",
        "report_date_cn": "",
        "overall_text": "",
        "target_rows": [],
        "focus_rows": [],
        "params": params,
    }

