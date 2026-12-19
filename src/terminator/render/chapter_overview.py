"""Shared chapter-overview references. Resolve only explicit scalar metric results."""
from __future__ import annotations

from math import isfinite

from terminator.config.profile import OVERVIEW_REF, overview_metric_ids  # re-exported for callers
from terminator.render.finding_references import resolve_fact_fields


def overview_values(results: dict) -> dict[str, dict[str, str]]:
    values = {}
    for metric, result in results.items():
        if not isinstance(result, dict):
            continue
        fields = {}
        for key, value in result.items():
            if not isinstance(key, str) or key.startswith("_"):
                continue
            if isinstance(value, bool):
                fields[key] = "是" if value else "否"
            elif isinstance(value, int):
                fields[key] = f"{value:,}"
            elif isinstance(value, float) and isfinite(value):
                fields[key] = f"{value:,.12g}"
        if fields:
            values[metric] = fields
    return values


def overview_preview(text: object, lookup, *, display=None, fetched: bool = True) -> dict | None:
    if not isinstance(text, str) or not text.strip():
        return None
    resolved = resolve_fact_fields(text.strip(), OVERVIEW_REF, lookup, display=display,
                                   fetched=fetched, overview=True)
    return {"source": text, **resolved}


def render_chapter_overview(text: object, report_data: dict, *, chapter=None, display=None) -> str:
    from terminator.render.renderers_core import _find_metric_result
    from terminator.report_findings import note_check

    resolved = overview_preview(text, lambda metric: _find_metric_result(report_data, metric), display=display)
    if not resolved:
        return ""
    for issue in resolved["issues"]:
        note_check(chapter, "章节概要", issue.get("metric") or "", kind=issue["kind"],
                   reference=issue["ref"], reason=issue["reason"])
    return resolved["text"]
