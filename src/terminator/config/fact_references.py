"""The explicit, persisted field reference syntax for findings and overviews."""
from __future__ import annotations

import re

_METRIC = r"([A-Za-z_][A-Za-z0-9_-]*)"
_PATH = r"([A-Za-z_][A-Za-z0-9_.-]*)"
_FORMAT = r"(?::([a-z][a-z0-9_]*))?"
_ATTACHED_UNIT = r"(?P<unit>[ \t]*(?:个百分点|小时|分钟|万元|千元|万件|万条|%|％|秒|元|万|条|件|次|人))?"


def _tokens(body: str) -> re.Pattern:
    return re.compile(r"(?:\{\{" + body + r"\}\}|\{" + body + r"\})" + _ATTACHED_UNIT)


FINDING_FIELDS = _tokens(r"(?:" + _METRIC + "::)?" + _PATH + _FORMAT)
EXPLICIT_FIELDS = _tokens(_METRIC + "::" + _PATH + _FORMAT)
OVERVIEW_REF = _tokens(_METRIC + r"(?:::|\.)" + _PATH + _FORMAT)


def parts(match: re.Match) -> tuple[str | None, str, str | None]:
    return (match[1], match[2], match[3]) if match[2] is not None else (match[4], match[5], match[6])


def metric_ids(text: object, pattern: re.Pattern) -> tuple[str, ...]:
    if not isinstance(text, str):
        return ()
    return tuple(dict.fromkeys(metric for match in pattern.finditer(text)
                               if (metric := parts(match)[0])))


def finding_metric_ids(block: dict):
    if block.get("ledger_only"):
        return
    if block.get("type") == "row":
        for child in block.get("blocks") or []:
            if isinstance(child, dict):
                yield from finding_metric_ids(child)
        return
    if block.get("type", "findings") != "findings":
        return
    for item in block.get("items") or []:
        if isinstance(item, dict):
            yield from metric_ids(item.get("text"), FINDING_FIELDS)

PROSE_SLOTS = {
    "text": ("text",), "template": ("text",), "scope": ("text",),
    "table": ("lead", "note", "tail"), "chart": ("lead", "note", "tail"),
}


def prose_metric_ids(block: dict):
    if block.get("ledger_only"):
        return
    kind = block.get("type", "table")
    if kind == "evidence_paragraphs":
        if isinstance(metric := block.get("aux_evidence_metric"), str) and metric:
            yield metric
    if kind == "row":
        for child in block.get("blocks") or []:
            if isinstance(child, dict):
                yield from prose_metric_ids(child)
    else:
        for slot in PROSE_SLOTS.get(kind, ()):
            yield from metric_ids(block.get(slot), EXPLICIT_FIELDS)
