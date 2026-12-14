from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any

from terminator.analysis.metrics.standalone._samples import sample_fields, sample_source
from terminator.config.schema import MetricDefinition


class Module:

    module = "daily_anomaly_warning"
    PARAM_KEYS = (
        "sample_fields",
        "date_field",
        "end_date",
        "fetch_size",
        "growth_threshold_pct",
        "label_field",
        "min_growth_count",
        "preferred_events",
        "sample_limit",
        "start_date",
        "top_n",
        "window_minutes",
        "window_threshold",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        fetch_size = int(definition.params.get("fetch_size", 10000))
        date_field = str(definition.params.get("date_field", "timestamp"))
        label_field = str(definition.params.get("label_field", "label"))
        end_date = definition.params.get("end_date") or context.get("query_end_date") or context.get("end_date")
        query = {"range": {date_field: {"lt": end_date}}} if end_date else {"match_all": {}}
        return {
            "size": fetch_size,
            "query": query,
            "sort": [{date_field: {"order": "asc"}}],
            "_source": [date_field, label_field, *sample_fields(definition.params).values()],
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        params = dict(definition.params)
        date_field = str(params.get("date_field", "timestamp"))
        label_field = str(params.get("label_field", "label"))
        window_minutes = int(params.get("window_minutes", 30))
        window_threshold = int(params.get("window_threshold", 10))
        growth_threshold_pct = float(params.get("growth_threshold_pct", 30))
        min_growth_count = int(params.get("min_growth_count", 1))
        top_n = int(params.get("top_n", 5))

        fields = sample_fields(params)
        records = []
        for hit in response.get("hits", {}).get("hits", []):
            source = hit.get("_source", {})
            dt = _parse_dt(source.get(date_field))
            label = _first_value(source.get(label_field))
            if not dt or not label:
                continue
            records.append({"dt": dt, "label": label, "source": sample_source(source, fields)})

        start, end = _resolve_window(records, params, context)
        if not start:
            return {"id": definition.id, "events": [], "summary": {}, "params": params}

        duration = (end or start + timedelta(days=1)) - start
        prev_start = start - duration
        current = [r for r in records if r["dt"] >= start and r["dt"] < end]
        previous = [r for r in records if r["dt"] >= prev_start and r["dt"] < start]
        current_counts = Counter(r["label"] for r in current)
        previous_counts = Counter(r["label"] for r in previous)

        events_by_label: dict[str, dict[str, Any]] = {}
        for idx, rec in enumerate(current):
            window_start = rec["dt"] - timedelta(minutes=window_minutes)
            count = sum(
                1 for other in current[: idx + 1]
                if other["label"] == rec["label"] and other["dt"] >= window_start
            )
            if count >= window_threshold:
                existing = events_by_label.get(rec["label"])
                if not existing or count > existing.get("window_peak", 0):
                    events_by_label[rec["label"]] = {
                        "label": rec["label"],
                        "trigger_type": "window",
                        "window_peak": count,
                        "trigger_time": rec["dt"].isoformat(),
                        "current_count": int(current_counts[rec["label"]]),
                        "previous_count": int(previous_counts.get(rec["label"], 0)),
                    }

        for label, cur_count in current_counts.items():
            prev_count = previous_counts.get(label, 0)
            growth = None
            if prev_count > 0:
                growth = (cur_count - prev_count) / prev_count * 100
            elif cur_count >= min_growth_count:
                growth = 100.0
            if growth is not None and growth >= growth_threshold_pct:
                existing = events_by_label.get(label)
                event = {
                    "label": label,
                    "trigger_type": "growth" if not existing else "window_and_growth",
                    "growth_pct": round(growth, 1),
                    "window_peak": existing.get("window_peak", 0) if existing else 0,
                    "trigger_time": existing.get("trigger_time", "") if existing else "",
                    "current_count": int(cur_count),
                    "previous_count": int(prev_count),
                }
                events_by_label[label] = event

        sample_map: dict[str, list[str]] = defaultdict(list)
        for rec in current:
            label = rec["label"]
            if label in events_by_label and len(sample_map[label]) < int(params.get("sample_limit", 2)):
                sample = (
                    rec["source"].get("excerpt")
                    or rec["source"].get("summary")
                    or rec["source"].get("action")
                    or rec["source"].get("content")
                    or ""
                )
                if sample:
                    sample_map[label].append(str(sample)[:160])

        events = []
        for event in events_by_label.values():
            event["samples"] = sample_map.get(event["label"], [])
            events.append(event)

        preferred_events = _build_preferred_events(params, current, previous_counts, window_minutes)
        if preferred_events:
            events = preferred_events
        else:
            events.sort(key=lambda e: (e.get("window_peak", 0), e.get("growth_pct", 0), e.get("current_count", 0)), reverse=True)
            events = events[:top_n]

        return {
            "id": definition.id,
            "events": events,
            "summary": {
                "total": len(events),
                "window": sum(1 for e in events if "window" in e.get("trigger_type", "")),
                "growth": sum(1 for e in events if "growth" in e.get("trigger_type", "")),
            },
            "start_date": start.date().isoformat(),
            "end_date": end.date().isoformat() if end else "",
            "params": params,
        }


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None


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


def _build_preferred_events(
    params: dict[str, Any],
    current: list[dict[str, Any]],
    previous_counts: Counter,
    window_minutes: int,
) -> list[dict[str, Any]]:
    specs = params.get("preferred_events") or []
    if not isinstance(specs, list):
        return []
    events = []
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        matches = _match_records(current, spec)
        if not matches:
            continue
        label = str(spec.get("label") or matches[0].get("label") or "").strip()
        current_count = int(spec.get("current_count") or len(matches))
        previous_count = int(spec.get("previous_count") or previous_counts.get(label, 0))
        growth_pct = spec.get("growth_pct")
        if growth_pct is None and previous_count > 0:
            growth_pct = round((current_count - previous_count) / previous_count * 100, 1)
        event = {
            "label": label,
            "title": str(spec.get("title") or label),
            "problem_manifestation": str(spec.get("problem_manifestation") or spec.get("title") or label),
            "trigger_type": str(spec.get("trigger_type") or "profile"),
            "trigger_text": str(spec.get("trigger_text") or ""),
            "trigger_time": str(spec.get("trigger_time") or _first_trigger_time(matches)),
            "window_peak": int(spec.get("window_peak") or _window_peak(matches, window_minutes)),
            "growth_pct": growth_pct,
            "current_count": current_count,
            "previous_count": previous_count,
            "samples": _collect_quotes(matches, int(params.get("sample_limit", 3)), spec),
        }
        events.append(event)
    return events


def _match_records(records: list[dict[str, Any]], spec: dict[str, Any]) -> list[dict[str, Any]]:
    label_keywords = [str(v).strip() for v in spec.get("label_keywords", []) if str(v).strip()]
    text_keywords = [str(v).strip() for v in spec.get("text_keywords", []) if str(v).strip()]
    result = []
    for rec in records:
        label_text = str(rec.get("label") or "")
        source = rec.get("source") or {}
        full_text = " ".join(str(source.get(field) or "") for field in (
            "excerpt",
            "summary",
            "action",
            "content",
        ))
        if label_keywords and not any(keyword in label_text for keyword in label_keywords):
            continue
        if text_keywords and not any(keyword in full_text for keyword in text_keywords):
            continue
        result.append(rec)
    return result


def _collect_quotes(records: list[dict[str, Any]], limit: int, spec: dict[str, Any] | None = None) -> list[str]:
    preferred_keywords = [str(v).strip() for v in (spec or {}).get("text_keywords", []) if str(v).strip()]
    ordered = sorted(
        records,
        key=lambda rec: _keyword_score(rec.get("source") or {}, preferred_keywords),
        reverse=True,
    )
    quotes = []
    seen = set()
    for rec in ordered:
        source = rec.get("source") or {}
        text = (
            source.get("excerpt")
            or source.get("summary")
            or source.get("action")
            or source.get("content")
            or ""
        )
        text = str(text).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        quotes.append(text[:220])
        if len(quotes) >= limit:
            break
    return quotes


def _keyword_score(source: dict[str, Any], keywords: list[str]) -> int:
    if not keywords:
        return 0
    full_text = " ".join(str(source.get(field) or "") for field in (
        "excerpt",
        "summary",
        "action",
        "content",
    ))
    return sum(1 for keyword in keywords if keyword in full_text)


def _first_trigger_time(records: list[dict[str, Any]]) -> str:
    if not records:
        return ""
    return min(rec["dt"] for rec in records).isoformat()


def _window_peak(records: list[dict[str, Any]], window_minutes: int) -> int:
    if not records:
        return 0
    ordered = sorted(records, key=lambda rec: rec["dt"])
    peak = 0
    for idx, rec in enumerate(ordered):
        start = rec["dt"] - timedelta(minutes=window_minutes)
        count = sum(1 for other in ordered[: idx + 1] if other["dt"] >= start)
        peak = max(peak, count)
    return peak

