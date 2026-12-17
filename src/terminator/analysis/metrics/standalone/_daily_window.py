from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta
from typing import Any

from terminator.analysis.metrics.standalone._record_scan import chronological_query


def _end(params: dict, context: dict) -> str | None:
    return params.get("end_date") or context.get("query_end_date") or context.get("end_date")


def query(params: dict, context: dict, fields: list[str]) -> dict:
    field = str(params.get("date_field", "timestamp"))
    end = _end(params, context)
    scope = {"range": {field: {"lt": end}}} if end else {"match_all": {}}
    return chronological_query(scope, fields, field, int(params.get("fetch_size", 10000)))


def rows(hits: Iterable[dict], date_field: str, label_field: str) -> Iterator[tuple[datetime, str, dict]]:
    for hit in hits:
        source = hit.get("_source", {})
        dt = _parse_dt(source.get(date_field))
        label = first_value(source.get(label_field))
        if dt and label:
            yield dt, label, source


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def resolve(records: list[dict[str, Any]], params: dict[str, Any], context: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    start_text = params.get("start_date") or context.get("start_date")
    end_text = _end(params, context)
    if start_text:
        start = datetime.fromisoformat(str(start_text))
        end = datetime.fromisoformat(str(end_text)) if end_text else start + timedelta(days=1)
        return start, end
    if not records:
        return None, None
    latest = max(r["dt"] for r in records)
    start = datetime(latest.year, latest.month, latest.day)
    return start, start + timedelta(days=1)


def first_value(value: Any) -> str:
    if isinstance(value, list):
        return str(value[0]).strip() if value else ""
    if value is None:
        return ""
    return str(value).strip()
