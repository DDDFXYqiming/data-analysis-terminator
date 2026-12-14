from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
from terminator.logger import get_logger
import re
from typing import Any

from terminator.analysis.metrics.standalone._samples import sample_fields, sample_source
from terminator.config.schema import MetricDefinition

logger = get_logger()


class Module:

    module = "daily_top_problems"
    PARAM_KEYS = (
        "sample_fields",
        "category_field",
        "action_fallback",
        "chain_summary_template",
        "date_field",
        "end_date",
        "fetch_size",
        "llm_enrich",
        "llm_max_appeals_per_problem",
        "llm_max_chars_per_problem",
        "llm_prompt",
        "problem_field",
        "sample_limit",
        "source_fields",
        "start_date",
        "top_n",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        fetch_size = int(definition.params.get("fetch_size", 10000))
        date_field = str(definition.params.get("date_field", "timestamp"))
        problem_field = str(definition.params.get("problem_field", "label"))
        category_field = str(definition.params.get("category_field", "category"))
        source_fields = list(definition.params.get("source_fields", []))
        fields = [date_field, problem_field, category_field, *sample_fields(definition.params).values()]
        for field in source_fields:
            if field not in fields:
                fields.append(field)

        end_date = definition.params.get("end_date") or context.get("query_end_date") or context.get("end_date")
        if end_date:
            query = {"range": {date_field: {"lt": end_date}}}
        else:
            query = {"match_all": {}}

        return {
            "size": fetch_size,
            "query": query,
            "sort": [{date_field: {"order": "asc"}}],
            "_source": fields,
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = dict(definition.params)
        date_field = str(params.get("date_field", "timestamp"))
        problem_field = str(params.get("problem_field", "label"))
        category_field = str(params.get("category_field", "category"))
        top_n = int(params.get("top_n", 5))

        fields = sample_fields(params)
        records = []
        for hit in response.get("hits", {}).get("hits", []):
            source = hit.get("_source", {})
            dt = _parse_dt(source.get(date_field))
            problem = _first_value(source.get(problem_field))
            if not dt or not problem:
                continue
            records.append({"dt": dt, "problem": problem, "category": _first_value(source.get(category_field)), "source": sample_source(source, fields)})

        start, end = _resolve_window(records, params, context)
        if start:
            current_records = [r for r in records if r["dt"] >= start and (not end or r["dt"] < end)]
            cumulative_records = [r for r in records if r["dt"] < start]
            prev_start = start - ((end or start + timedelta(days=1)) - start)
            previous_records = [r for r in records if r["dt"] >= prev_start and r["dt"] < start]
        else:
            current_records = records
            cumulative_records = []
            previous_records = []

        current_counts = Counter(r["problem"] for r in current_records)
        cumulative_counts = Counter(r["problem"] for r in cumulative_records)
        previous_counts = Counter(r["problem"] for r in previous_records)
        daily_total = sum(current_counts.values())
        previous_total = sum(previous_counts.values())

        category_votes: dict[str, Counter] = defaultdict(Counter)
        samples: dict[str, list[dict[str, Any]]] = defaultdict(list)
        llm_samples: dict[str, list[dict[str, Any]]] = defaultdict(list)
        appeals: dict[str, list[str]] = defaultdict(list)
        current_ids = {id(rec) for rec in current_records}
        for rec in records:
            problem = rec["problem"]
            category = rec["category"]
            if category:
                category_votes[problem][category] += 1
            if id(rec) in current_ids:
                appeal = str(rec["source"].get("excerpt") or "").strip()
                if appeal:
                    appeals[problem].append(appeal)
                llm_samples[problem].append(_compact_sample(rec["source"]))
            if id(rec) in current_ids and len(samples[problem]) < int(params.get("sample_limit", 3)):
                samples[problem].append(rec["source"])

        items = []
        for rank, (problem, current_count) in enumerate(current_counts.most_common(top_n), 1):
            category = ""
            if category_votes[problem]:
                category = category_votes[problem].most_common(1)[0][0]
            brief = _pick_text(samples[problem], ["excerpt", "summary", "content"])
            action = _pick_text(samples[problem], ["action", "operation_action"])
            items.append({
                "rank": rank,
                "problem": problem,
                "brief": brief or problem,
                "category": category,
                "cumulative_count": int(cumulative_counts.get(problem, 0)),
                "current_count": int(current_count),
                "share": round(current_count / daily_total, 4) if daily_total else 0.0,
                "share_pct": round(current_count / daily_total * 100, 1) if daily_total else 0.0,
                "previous_count": int(previous_counts.get(problem, 0)),
                "optimization": action or params.get("action_fallback", ""),
                "samples": samples[problem],
                "llm_samples": llm_samples[problem],
                "appeals": appeals[problem],
                "sub_issues": [],
            })

        if not context.get("skip_llm") and _as_bool(params.get("llm_enrich", False)):
            _enrich_items_with_llm(items, params)

        chain_summary = _build_chain_summary(items, daily_total, params)

        growth = None
        if previous_total:
            growth = round((daily_total - previous_total) / previous_total * 100, 1)

        return {
            "id": definition.id,
            "items": items,
            "daily_total": int(daily_total),
            "previous_total": int(previous_total),
            "daily_growth_pct": growth,
            "start_date": start.date().isoformat() if start else "",
            "end_date": end.date().isoformat() if end else "",
            "report_date": start.date().isoformat() if start else "",
            "report_date_cn": _format_cn_date(start) if start else "",
            "chain_summary": chain_summary,
            "params": params,
        }


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _format_cn_date(value: datetime) -> str:
    return "%d年%d月%d日" % (value.year, value.month, value.day)


def _resolve_window(records: list[dict[str, Any]], params: dict[str, Any], context: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    start_text = params.get("start_date") or context.get("start_date")
    end_text = params.get("end_date") or context.get("query_end_date") or context.get("end_date")
    if start_text:
        start = datetime.fromisoformat(str(start_text))
        end = datetime.fromisoformat(str(end_text)) if end_text else start + timedelta(days=1)
        return start, end
    if not records:
        return None, None
    latest = max(r["dt"] for r in records)
    start = datetime(latest.year, latest.month, latest.day)
    return start, start + timedelta(days=1)


def _first_value(value: Any) -> str:
    if isinstance(value, list):
        return str(value[0]).strip() if value else ""
    if value is None:
        return ""
    return str(value).strip()


def _pick_text(samples: list[dict[str, Any]], fields: list[str]) -> str:
    for sample in samples:
        for field in fields:
            value = sample.get(field)
            if value:
                return str(value).strip()[:160]
    return ""


def _enrich_items_with_llm(items: list[dict[str, Any]], params: dict[str, Any]) -> None:
    if not items:
        return
    payload = []
    max_samples = int(params.get("llm_max_appeals_per_problem", 80))
    max_chars = int(params.get("llm_max_chars_per_problem", 5000))
    for item in items:
        samples = item.get("llm_samples") or []
        if not samples:
            appeals = _unique_nonempty(item.get("appeals", []))[:max_samples]
            samples = [{"excerpt": appeal} for appeal in appeals]
        sample_text = json.dumps(samples[:max_samples], ensure_ascii=False, indent=2)
        payload.append({
            "rank": item.get("rank"),
            "problem": item.get("problem"),
            "category": item.get("category"),
            "current_count": item.get("current_count"),
            "samples": sample_text[:max_chars],
        })

    prompt = str(params.get("llm_prompt") or _default_enrich_prompt()).format(
        payload=json.dumps(payload, ensure_ascii=False, indent=2)
    )
    try:
        from terminator.config.settings import get_settings
        from terminator.llm_client import OpenAICompatibleClient

        llm = OpenAICompatibleClient(get_settings())
        response = llm.chat(prompt)
        enriched = _parse_enrich_response(response)
    except Exception as exc:
        logger.warning("daily_top_problems LLM enrichment failed: %s", exc)
        return

    by_problem = {str(row.get("problem", "")).strip(): row for row in enriched}
    for item in items:
        row = by_problem.get(str(item.get("problem", "")).strip())
        if not row:
            continue
        brief = str(row.get("brief", "")).strip()
        optimization = str(row.get("optimization", "")).strip()
        sub_issues = _normalize_sub_issues(row.get("sub_issues"))
        if brief:
            item["brief"] = brief[:260]
        if optimization:
            item["optimization"] = optimization[:320]
        if sub_issues:
            item["sub_issues"] = sub_issues


def _default_enrich_prompt() -> str:
    return (
        "根据样本逐项概括主要现象并给出改进建议。仅引用原文，保留已有频次和比例，缺失数值留空。"
        "返回 JSON 数组，包含 problem、brief、optimization 和 sub_issues。"
        "每个子项包含 title、count、share_pct、description、quotes。\n{payload}"
    )


def _parse_enrich_response(text: str) -> list[dict[str, Any]]:
    raw = text.strip()
    match = re.search(r"\[[\s\S]*\]", raw)
    if match:
        raw = match.group(0)
    data = json.loads(raw)
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def _unique_nonempty(values: list[Any]) -> list[str]:
    seen = set()
    result = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _compact_sample(source: dict[str, Any]) -> dict[str, str]:
    fields = [
        "excerpt",
        "summary",
        "action",
        "operation_action",
        "region",
        "content",
    ]
    result: dict[str, str] = {}
    for field in fields:
        value = source.get(field)
        text = str(value or "").strip()
        if not text:
            continue
        if field == "content":
            text = text[:600]
        result[field] = text
    return result


def _normalize_sub_issues(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result = []
    for row in value:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        description = str(row.get("description") or "").strip()
        if not title and not description:
            continue
        quotes = row.get("quotes") or []
        if isinstance(quotes, str):
            quotes = [quotes]
        clean_quotes = _unique_nonempty(list(quotes))[:3]
        result.append({
            "title": title or description[:24],
            "count": _safe_int(row.get("count")),
            "share_pct": _safe_float(row.get("share_pct")),
            "description": description,
            "quotes": [q[:180] for q in clean_quotes],
        })
    return result[:4]


def _build_chain_summary(items: list[dict[str, Any]], daily_total: int, params: dict[str, Any]) -> str:
    if not items or not daily_total:
        return ""
    top5 = items[:5]
    issue_chain = " → ".join(str(item.get("problem", "")) for item in top5 if item.get("problem"))
    top3_pct = sum(float(item.get("share_pct") or 0) for item in top5[:3])
    later_pct = sum(float(item.get("share_pct") or 0) for item in top5[3:5])
    tpl = str(params.get("chain_summary_template") or "")
    if not tpl:
        return ""
    return tpl.format(
        issue_chain=issue_chain,
        top3_pct=round(top3_pct, 1),
        later_pct=round(later_pct, 1),
    )


def _safe_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _safe_float(value: Any) -> float:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return 0.0


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)

