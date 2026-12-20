"""Audit authored prose where the body renderer has verifiable metric evidence."""
from __future__ import annotations

from terminator.config.fact_references import EXPLICIT_FIELDS
from terminator.render.authored_claims import manual_claims
from terminator.render.finding_references import numbered_references, resolve_fact_fields

_LABELS = {"text": "正文", "lead": "前导说明", "note": "表注", "tail": "段尾说明"}
_TITLES = {"text": "正文", "scope": "数据范围", "template": "正文模板", "table": "表格", "chart": "图表"}


def review_prose(source: str, *, slot: str, lookup, render_legacy, display=None, numbering=None,
                 preview_titles: dict | None = None, numbering_enabled: bool = False,
                 fetched: bool = True, authored: bool = True, bind_field=None) -> dict:
    issues = []

    def render_copy(copy):
        resolved = resolve_fact_fields(copy, EXPLICIT_FIELDS, lookup, display=display, fetched=fetched,
                                       render_literals=render_legacy, bind_field=bind_field)
        issues.extend(resolved["issues"])
        return resolved["text"]

    refs = numbered_references(source, numbering=numbering, preview_titles=preview_titles,
                               numbering_enabled=numbering_enabled, render_copy=render_copy)
    manual = manual_claims(source, EXPLICIT_FIELDS, scope=slot) if authored else []
    return {"source": source, "text": refs["text"] + ("〔手写内容待核对〕" if manual else ""),
            "issues": [*issues, *refs["issues"], *manual]}


def report_prose(source: str, *, block: dict, section, position: str, slot: str, **options) -> str:
    from terminator.report_findings import note_check

    from terminator.render.prose_anchors import binder

    numbering = options.get("numbering")
    result = review_prose(source, slot=slot, bind_field=binder(section, position, slot, numbering), **options)
    if numbering is None or not numbering.collect_only:
        kind = block.get("type", "table")
        label = "图注" if slot == "note" and kind == "chart" else _LABELS[slot]
        title = str(block.get("title") or _TITLES.get(kind) or "内容")
        location = " · ".join(part for part in (position, title[:95], label) if part)
        for issue in result["issues"]:
            note_check(section, location, issue.get("metric") or str(block.get("metric") or ""),
                       kind=issue["kind"], reference=issue["ref"], reason=issue["reason"], category=issue.get("category"))
    return result["text"]
