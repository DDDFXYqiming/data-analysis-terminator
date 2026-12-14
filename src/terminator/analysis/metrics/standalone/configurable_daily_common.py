from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
import json
from terminator.logger import get_logger
import random
import re
import time
from typing import Any

logger = get_logger()


def build_source_query(params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    date_field = str(params.get("date_field", "timestamp"))
    fetch_size = int(params.get("fetch_size", 10000))
    end_date = params.get("query_end_date") or context.get("query_end_date") or params.get("end_date") or context.get("end_date")
    query = {"range": {date_field: {"lt": end_date}}} if end_date else {"match_all": {}}
    return {
        "size": fetch_size,
        "query": query,
        "sort": [{date_field: {"order": "asc"}}],
        "_source": source_fields(params),
    }


def source_fields(params: dict[str, Any]) -> list[str]:
    defaults = [
        params.get("date_field", "timestamp"),
        params.get("label_field", "label"),
        params.get("province_field", "region"),
        params.get("category_field", "category"),
        params.get("summary_field", "summary"),
        params.get("appeal_field", "excerpt"),
        params.get("content_field", "content"),
        params.get("phone_field"),
    ]
    groups = [params.get("group") or {}, *(params.get("row_groups") or [])]
    for group in groups:
        defaults.append((group.get("match") or {}).get("field"))
    configured = params.get("source_fields") or []
    return [str(v) for v in dict.fromkeys([*defaults, *configured]) if v]


def records_from_hits(hits: list[dict[str, Any]], params: dict[str, Any]) -> list[dict[str, Any]]:
    date_field = str(params.get("date_field", "timestamp"))
    label_field = str(params.get("label_field", "label"))
    aliases = params.get("label_aliases") or {}
    records: list[dict[str, Any]] = []
    for hit in hits:
        source = hit.get("_source") or {}
        dt = parse_dt(source.get(date_field))
        raw_label = first_value(source.get(label_field))
        if not dt or not raw_label:
            continue
        label = aliases.get(raw_label, raw_label)
        records.append({"dt": dt, "label": label, "source": source})
    return records


def records_from_response(response: dict[str, Any], params: dict[str, Any]) -> list[dict[str, Any]]:
    return records_from_hits(response.get("hits", {}).get("hits", []), params)


def scroll_fetch_all(es_client: Any, index: str, query_body: dict[str, Any]) -> list[dict[str, Any]]:
    body = dict(query_body)
    body["size"] = min(body.get("size", 1000), 10000)
    source = body.pop("_source", None)
    if source:
        body["_source"] = source

    resp = es_client.search(index=index, body=body, scroll="2m")
    scroll_id = resp.get("_scroll_id")
    if not scroll_id:
        logger.warning("ES search returned no scroll_id, falling back to first page")
        return resp.get("hits", {}).get("hits", [])

    hits = resp.get("hits", {}).get("hits", [])
    all_hits = list(hits)

    while hits:
        resp = es_client.scroll(scroll_id=scroll_id, scroll="2m")
        scroll_id = resp.get("_scroll_id")
        hits = resp.get("hits", {}).get("hits", [])
        all_hits.extend(hits)

    if scroll_id:
        try:
            es_client.clear_scroll(scroll_id=scroll_id)
        except Exception:
            pass

    logger.info("Scroll fetched %s records from %s", len(all_hits), index)
    return all_hits


def resolve_windows(records: list[dict[str, Any]], params: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    if not records:
        return {"start": None, "end": None, "previous_start": None, "current": [], "previous": [], "cumulative": []}
    report_date = params.get("report_date") or context.get("start_date")
    if report_date:
        start = datetime.fromisoformat(str(report_date)[:10])
    else:
        latest = max(r["dt"] for r in records)
        start = datetime(latest.year, latest.month, latest.day)
    end = start + timedelta(days=int(params.get("window_days", 1)))
    previous_start = start - (end - start)
    cumulative_start_date = params.get("cumulative_start_date")
    if cumulative_start_date:
        try:
            cum_start = datetime.fromisoformat(str(cumulative_start_date)[:10])
            cumulative = [r for r in records if cum_start <= r["dt"] < end]
        except (ValueError, TypeError):
            cumulative = [r for r in records if r["dt"] < end]
    else:
        cumulative = [r for r in records if r["dt"] < end]
    return {
        "start": start,
        "end": end,
        "previous_start": previous_start,
        "current": [r for r in records if start <= r["dt"] < end],
        "previous": [r for r in records if previous_start <= r["dt"] < start],
        "cumulative": cumulative,
    }


def filter_records(records: list[dict[str, Any]], match: dict[str, Any]) -> list[dict[str, Any]]:
    field = match.get("field")
    contains = [str(v) for v in match.get("contains", [])]
    equals = [str(v) for v in match.get("equals", [])]
    if not field:
        return list(records)
    result = []
    for rec in records:
        value = str(first_value((rec.get("source") or {}).get(str(field))) or "")
        if contains and any(token in value for token in contains):
            result.append(rec)
        elif equals and value in equals:
            result.append(rec)
    return result


def build_ranked_rows(group: dict[str, Any], buckets: dict[str, list[dict[str, Any]]], params: dict[str, Any]) -> list[dict[str, Any]]:
    current = buckets["current"]
    previous = buckets["previous"]
    cumulative = buckets["cumulative"]
    current_counts = Counter(r["label"] for r in current)
    previous_counts = Counter(r["label"] for r in previous)
    cumulative_counts = Counter(r["label"] for r in cumulative)
    top_n = int(group.get("top_n", 5))
    records_by_label: dict[str, list[dict[str, Any]]] = {}
    for r in current:
        records_by_label.setdefault(r["label"], []).append(r)

    def label_has_quote(label: str) -> bool:
        for r in records_by_label.get(label, []):
            if format_quote(r.get("source") or {}, params):
                return True
        return False

    ranked = sorted(
        current_counts.items(),
        key=lambda kv: (-kv[1], 0 if label_has_quote(kv[0]) else 1),
    )
    rows = []
    for label, count in ranked[:top_n]:
        growth = growth_pct(count, previous_counts.get(label, 0))
        rows.append({
            "category": label,
            "description": fallback_description(label, group, params),
            "cumulative_count": cumulative_counts.get(label, count),
            "current_count": count,
            "previous_count": previous_counts.get(label, 0),
            "growth_pct": growth,
            "growth_text": format_growth(growth, params),
            "share_pct": round(count / len(current) * 100, 1) if current else 0.0,
            "share_of_type_pct": round(count / len(current) * 100, 1) if current else 0.0,
            "quotes": quote_summaries(records_by_label.get(label, []), params),
            "row_type": str(group.get("id") or ""),
        })
    return rows


def enrich_rows(rows: list[dict[str, Any]], group: dict[str, Any], current_records: list[dict[str, Any]], params: dict[str, Any]) -> None:
    llm_cfg = params.get("row_llm") or {}
    prompt_template = llm_cfg.get("prompt")
    if not rows or not prompt_template:
        return
    llm = llm_client()
    required = as_bool(llm_cfg.get("required", False))
    if not llm:
        if required:
            raise RuntimeError("row LLM enrichment is required but LLM is unavailable")
        return

    max_samples = int(llm_cfg.get("max_samples_per_label", 20))
    max_chars = int(llm_cfg.get("max_chars_per_label", 1200))
    max_attempts = max(1, int(llm_cfg.get("max_attempts", 1)))
    quote_limit = int(params.get("quote_limit", 2))
    max_briefs = max(1, int(llm_cfg.get("max_briefs_per_label", 200)))
    records_by_label: dict[str, list[dict[str, Any]]] = {}
    for rec in current_records:
        records_by_label.setdefault(rec["label"], []).append(rec)

    for row in rows:
        label = str(row.get("category") or "")
        label_records = records_by_label.get(label, [])
        total_count = len(label_records)
        if len(label_records) <= max_briefs:
            brief_records = label_records
        else:
            step = len(label_records) / max_briefs
            brief_records = [label_records[int(i * step)] for i in range(max_briefs)]
        all_briefs = [brief_payload(r, params) for r in brief_records]
        all_briefs = [b for b in all_briefs if any(b.values())]
        samples = [sample_payload(r, params) for r in label_records]
        samples = [s for s in samples if any(s.values())]
        if len(samples) > max_samples:
            samples = random.sample(samples, max_samples)
        available_quotes = [s.get("quote", "") for s in samples if s.get("quote")]
        payload = {
            "group": {k: v for k, v in group.items() if k != "match"},
            "row": row,
            "total_count": total_count,
            "samples": samples,
            "all_briefs": all_briefs,
        }
        prompt = str(prompt_template).format(
            payload=json.dumps(payload, ensure_ascii=False, indent=2)[:max_chars],
            label=label,
            count=row.get("current_count", 0),
            total_count=total_count,
            group_label=group.get("label", group.get("id", "")),
        )
        last_error: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                parsed = parse_json_rows(timed_chat(llm, prompt, f"ranked-row[{label}]"))
                if not parsed:
                    raise RuntimeError("empty row LLM result for %s" % label)
                enriched = parsed[0]
                description = sanitize(strip_html(str(enriched.get("description", ""))).strip(), params)
                description = sanitize_quote_text(description, params)
                if description:
                    row["description"] = description
                quotes = validate_quotes(enriched.get("quotes"), available_quotes, quote_limit)
                if quotes:
                    if len(quotes) < quote_limit:
                        existing = row.get("quotes", [])
                        for q in existing:
                            if q not in quotes:
                                quotes.append(q)
                                if len(quotes) >= quote_limit:
                                    break
                    row["quotes"] = quotes
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                if attempt < max_attempts:
                    time.sleep(float(llm_cfg.get("retry_sleep_seconds", 1.0)))
        if last_error:
            if required:
                raise last_error
            logger.exception("Row enrichment failed for %s", label, exc_info=last_error)


def group_buckets(windows: dict[str, Any], group: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    match = group.get("match") or {}
    return {
        "current": filter_records(windows.get("current", []), match),
        "previous": filter_records(windows.get("previous", []), match),
        "cumulative": filter_records(windows.get("cumulative", []), match),
    }


def top_items(records: list[dict[str, Any]], field: str, top_n: int) -> list[dict[str, Any]]:
    counts = Counter(first_value((r.get("source") or {}).get(field)) for r in records)
    counts.pop("", None)
    return [{"name": name, "count": count} for name, count in counts.most_common(top_n)]


def rows_text(rows: list[dict[str, Any]]) -> str:
    return "、".join("%s（%s，占比%.1f%%）" % (r.get("category"), r.get("current_count"), r.get("share_of_type_pct", 0.0)) for r in rows[:3]) or "/"


def inline_text(rows: list[dict[str, Any]]) -> str:
    return "、".join("%s（%s件）" % (r.get("category"), r.get("current_count")) for r in rows[:3]) or "/"


def items_text(items: list[dict[str, Any]]) -> str:
    return "、".join("%s（%s件）" % (i.get("name"), i.get("count")) for i in items) or "/"


def concentration_text(value: float) -> str:
    if value >= 90:
        return "超九成"
    if value >= 80:
        return "超八成"
    if value >= 70:
        return "超七成"
    if value >= 60:
        return "超六成"
    if value >= 50:
        return "超五成"
    if value >= 40:
        return "近四成"
    if value >= 30:
        return "超三成"
    if value >= 20:
        return "近二成"
    if value >= 10:
        return "近一成"
    return "不足一成"


def province_growth_text(group_records: dict[str, dict[str, list[dict[str, Any]]]], params: dict[str, Any]) -> str:
    growth_cfg = params.get("province_growth") or {}
    group_id = str(growth_cfg.get("group_id") or "")
    if not group_id or group_id not in group_records:
        return ""
    province_field = str(params.get("province_field", "region"))
    current = Counter(first_value(r["source"].get(province_field)) for r in group_records[group_id].get("current", []))
    previous = Counter(first_value(r["source"].get(province_field)) for r in group_records[group_id].get("previous", []))
    current.pop("", None)
    previous.pop("", None)
    entries = []
    for province, count in current.items():
        delta = count - previous.get(province, 0)
        if delta > 0:
            entries.append((province, delta))
    preferred = [str(v) for v in growth_cfg.get("tie_order", [])]
    rank = {name: idx for idx, name in enumerate(preferred)}
    entries.sort(key=lambda x: (-x[1], rank.get(x[0], len(rank)), x[0]))
    return "、".join("%s（+%s件）" % (name, delta) for name, delta in entries[:int(growth_cfg.get("top_n", 3))])


def empty_daily_result(metric_id: str, params: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": metric_id,
        "daily_total": 0,
        "previous_total": 0,
        "daily_growth_pct": None,
        "start_date": "",
        "end_date": "",
        "report_date": "",
        "report_date_cn": "",
        "params": params,
        "is_first_report": False,
    }


def daily_meta(metric_id: str, params: dict[str, Any], records: list[dict[str, Any]], windows: dict[str, Any]) -> dict[str, Any]:
    start = windows.get("start")
    end = windows.get("end")
    current = windows.get("current", [])
    previous = windows.get("previous", [])
    if not start or not end:
        return empty_daily_result(metric_id, params)
    return {
        "id": metric_id,
        "daily_total": len(current),
        "previous_total": len(previous),
        "daily_growth_pct": growth_pct(len(current), len(previous)),
        "start_date": start.date().isoformat(),
        "end_date": end.date().isoformat(),
        "report_date": start.date().isoformat(),
        "report_date_cn": format_cn_date(start),
        "params": params,
        "is_first_report": bool(start.date() == min(r["dt"] for r in records).date()),
    }


def fallback_description(label: str, group: dict[str, Any], params: dict[str, Any]) -> str:
    template = group.get("fallback_description_template") or params.get(
        "row_fallback_description_template",
        "主要类别为{label}。",
    )
    return sanitize(str(template).format(label=label), params)


def sample_payload(record: dict[str, Any], params: dict[str, Any]) -> dict[str, str]:
    source = record.get("source") or {}
    return {
        "label": record.get("label", ""),
        "quote": format_quote(source, params),
        "summary": sanitize(str(source.get(str(params.get("summary_field", "summary"))) or ""), params),
        "appeal": sanitize(str(source.get(str(params.get("appeal_field", "excerpt"))) or ""), params),
        "content": sanitize(str(source.get(str(params.get("content_field", "content"))) or "")[:300], params),
    }


def brief_payload(record: dict[str, Any], params: dict[str, Any]) -> dict[str, str]:
    source = record.get("source") or {}
    summary_max = int(params.get("brief_summary_max_chars", 50))
    appeal_max = int(params.get("brief_appeal_max_chars", 50))
    return {
        "summary": sanitize(str(source.get(str(params.get("summary_field", "summary"))) or ""), params)[:summary_max],
        "appeal": sanitize(str(source.get(str(params.get("appeal_field", "excerpt"))) or ""), params)[:appeal_max],
    }


def quote_summaries(records: list[dict[str, Any]], params: dict[str, Any]) -> list[str]:
    quotes = []
    for rec in records:
        quote = format_quote(rec.get("source") or {}, params)
        if quote and quote not in quotes:
            quotes.append(quote)
        if len(quotes) >= int(params.get("quote_limit", 2)):
            break
    return quotes


def format_quote(source: dict[str, Any], params: dict[str, Any]) -> str:
    summary_field = str(params.get("summary_field", "summary"))
    province_field = str(params.get("province_field", "region"))
    phone_field = str(params.get("phone_field", ""))
    values = {k: sanitize(str(v or ""), params) for k, v in source.items()}
    values["summary"] = sanitize(str(source.get(summary_field) or ""), params)
    values["province"] = sanitize(str(source.get(province_field) or ""), params)
    values["phone_tail"] = phone_tail(source.get(phone_field)) if phone_field else ""
    text = str(params.get("quote_template") or "{summary}").format(**values).strip()
    if not values.get("summary"):
        return ""
    return sanitize_quote_text(text, params)


def validate_quotes(values: Any, available: list[str], limit: int) -> list[str]:
    requested = values if isinstance(values, list) else []
    result = []
    for item in requested:
        text = strip_html(str(item or "")).strip()
        for original in available:
            if text == original or (text and text in original) or (original and original in text):
                if original not in result:
                    result.append(original)
                break
        if len(result) >= limit:
            break
    return result


def parse_json_rows(text: str) -> list[dict[str, Any]]:
    raw = strip_fence(text)
    match = re.search(r"\[\s*\{[\s\S]*?\}\s*\]", raw)
    if match:
        raw = match.group(0)
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return _extract_rows_regex(raw)
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        return [data]
    return []


def _extract_rows_regex(raw: str) -> list[dict[str, Any]]:
    label_re = re.compile(r'"label"\s*:\s*"((?:[^"\\]|\\.)*)"')
    desc_re = re.compile(r'"description"\s*:\s*"((?:[^"\\]|\\.)*)"')
    quotes_re = re.compile(r'"quotes"\s*:\s*\[([\s\S]*?)\]')
    item_re = re.compile(r'"((?:[^"\\]|\\.)*)"')

    def unesc(s: str) -> str:
        try:
            return json.loads('"' + s + '"')
        except Exception:
            return s

    labels = list(label_re.finditer(raw))
    if not labels:
        return []
    rows: list[dict[str, Any]] = []
    for i, lm in enumerate(labels):
        start = lm.start()
        end = labels[i + 1].start() if i + 1 < len(labels) else len(raw)
        block = raw[start:end]
        dm = desc_re.search(block)
        qm = quotes_re.search(block)
        description = unesc(dm.group(1)) if dm else ""
        quotes = [unesc(q) for q in item_re.findall(qm.group(1))] if qm else []
        if description or quotes:
            rows.append({"label": unesc(lm.group(1)), "description": description, "quotes": quotes})
    return rows


def llm_client():
    from terminator.config.settings import get_settings
    from terminator.llm_client import OpenAICompatibleClient

    llm = OpenAICompatibleClient(get_settings())
    return llm


def timed_chat(llm: Any, prompt: str, tag: str) -> str:
    start = time.perf_counter()
    try:
        return llm.chat(prompt)
    finally:
        logger.info("LLM %s finished in %.2fs", tag, time.perf_counter() - start)


def growth_pct(cur: int, prev: int) -> float | None:
    if prev == 0:
        return None if cur else 0.0
    return round((cur - prev) / prev * 100, 1)


def format_growth(value: float | None, params: dict[str, Any]) -> str:
    if value is None:
        return str(params.get("growth_no_data_text", "/"))
    if value > 0:
        return str(params.get("growth_positive_template", "+{value:.1f}%")).format(value=value)
    if value < 0:
        return str(params.get("growth_negative_template", "{value:.1f}%")).format(value=value)
    return str(params.get("growth_zero_text", "0%"))


def sanitize(text: str, params: dict[str, Any]) -> str:
    result = str(text or "")
    aliases = list((params.get("label_aliases") or {}).values())
    aliases_sorted = sorted(set(aliases), key=len, reverse=True)
    mapping: dict[str, str] = {}
    for idx, alias in enumerate(aliases_sorted):
        if alias and alias in result:
            placeholder = "\x00LBL%d\x00" % idx
            mapping[placeholder] = alias
            result = result.replace(alias, placeholder)
    for old, new in (params.get("text_replacements") or {}).items():
        result = result.replace(str(old), str(new))
    for placeholder, original in mapping.items():
        result = result.replace(placeholder, original)
    return result.strip()


def sanitize_quote_text(text: str, params: dict[str, Any]) -> str:
    result = str(text or "")
    for old, new in (params.get("quote_text_replacements") or {}).items():
        result = result.replace(str(old), str(new))
    return result.strip()


def first_value(value: Any) -> str:
    if isinstance(value, list):
        return str(value[0]).strip() if value else ""
    if value is None:
        return ""
    if isinstance(value, float) and value != value:
        return ""
    return str(value).strip()


def parse_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def format_cn_date(value: datetime) -> str:
    return f"{value.year}年{value.month}月{value.day}日"


def format_short_cn_date(value: datetime) -> str:
    return f"{value.month}月{value.day}日"


def phone_tail(value: Any) -> str:
    digits = re.sub(r"\D+", "", str(value or ""))
    return digits[-4:] if digits else ""


def strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "")


def strip_fence(text: str) -> str:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:\w+)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    return raw.strip()


def as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)

