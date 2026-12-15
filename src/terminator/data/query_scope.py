from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any


def query_context(
    start_date: str | None, end_date: str | None, data_config: dict[str, Any], default_index: str,
) -> dict[str, Any]:
    date_field = str(data_config.get("date_field") or "timestamp")
    month_field = str(data_config.get("month_field") or "data_month")
    target_month = str(data_config.get("target_month") or "").strip()
    must: list[dict[str, Any]] = []
    query_end_date = None
    if start_date or end_date:
        range_def: dict[str, Any] = {}
        if start_date:
            range_def["gte"] = start_date
        if end_date:
            try:
                _d = datetime.strptime(end_date[:10], "%Y-%m-%d")
                query_end_date = (_d + timedelta(days=1)).date().isoformat()
            except ValueError:
                query_end_date = end_date
            range_def["lt"] = query_end_date
        must.append({"range": {date_field: range_def}})
    if target_month:
        must.append({"term": {month_field: target_month}})
    ctx: dict[str, Any] = {"start_date": start_date, "end_date": end_date}
    ctx["es_index"] = data_config.get("es_index") or default_index
    if not must:
        ctx["query"] = {"match_all": {}}
        return ctx
    ctx["query"] = {"bool": {"must": must}} if len(must) > 1 else must[0]
    if target_month:
        ctx["target_month"] = target_month
    if query_end_date:
        ctx["query_end_date"] = query_end_date
    return ctx
