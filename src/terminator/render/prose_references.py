"""Audit authored prose where the body renderer has verifiable metric evidence."""
from __future__ import annotations

import re

from terminator.config.fact_references import EXPLICIT_FIELDS
from terminator.render.finding_references import numbered_references, resolve_fact_fields

_LABELS = {"text": "正文", "lead": "前导说明", "note": "表注", "tail": "段尾说明"}
_TITLES = {"text": "正文", "scope": "数据范围", "template": "正文模板", "table": "表格", "chart": "图表"}
_LITERAL_NUMBER = re.compile(r"(?<![A-Za-z0-9_.])[-+]?\d[\d,]*(?:\.\d+)?\s*(?:[%％]|个百分点|万条|万件|条|件|人次|人|小时|分钟)")
_CLAIM = re.compile(r"(?:已|按[^，。；\n]{0,22})去重|去重(?:后|数|统计)|不重复计数|(?:以|按)[^，。；\n]{1,30}(?:为分母|作为分母)")


def _manual_issues(source: str, slot: str) -> list[dict]:
    authored = EXPLICIT_FIELDS.sub(" ", source)
    checks = []
    if _LITERAL_NUMBER.search(authored):
        checks.append({"kind": "manual_review", "ref": "固定数字",
                       "reason": "固定数字未按当前指标核验；请以实际统计和报告期核对"})
    if slot == "note" and _CLAIM.search(authored):
        checks.append({"kind": "manual_review", "ref": "去重或分母口径",
                       "reason": "注释声称去重或指定了分母；请与实际指标口径核对"})
    return checks


def review_prose(source: str, *, slot: str, lookup, render_legacy, display=None, numbering=None,
                 preview_titles: dict | None = None, numbering_enabled: bool = False,
                 fetched: bool = True, authored: bool = True) -> dict:
    issues = []

    def render_copy(copy):
        resolved = resolve_fact_fields(copy, EXPLICIT_FIELDS, lookup, display=display, fetched=fetched,
                                       render_literals=render_legacy)
        issues.extend(resolved["issues"])
        return resolved["text"]

    refs = numbered_references(source, numbering=numbering, preview_titles=preview_titles,
                               numbering_enabled=numbering_enabled, render_copy=render_copy)
    manual = _manual_issues(source, slot) if authored else []
    return {"source": source, "text": refs["text"] + ("〔手写内容待核对〕" if manual else ""),
            "issues": [*issues, *refs["issues"], *manual]}


def report_prose(source: str, *, block: dict, section, position: str, slot: str, **options) -> str:
    from terminator.report_findings import note_check

    result = review_prose(source, slot=slot, **options)
    numbering = options.get("numbering")
    if numbering is None or not numbering.collect_only:
        kind = block.get("type", "table")
        label = "图注" if slot == "note" and kind == "chart" else _LABELS[slot]
        title = str(block.get("title") or _TITLES.get(kind) or "内容")
        location = " · ".join(part for part in (position, title[:95], label) if part)
        for issue in result["issues"]:
            note_check(section, location, issue.get("metric") or str(block.get("metric") or ""),
                       kind=issue["kind"], reference=issue["ref"], reason=issue["reason"])
    return result["text"]
