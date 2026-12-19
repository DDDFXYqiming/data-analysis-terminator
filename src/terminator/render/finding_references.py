"""Resolve configured finding copy without changing the saved templates or guessing a metric."""
from __future__ import annotations

import re
from math import isfinite
from typing import Any

from terminator.render.table_rows import path_value

_FIELD = r"([A-Za-z_][A-Za-z0-9_.]*)(?::([a-z][a-z0-9_]*))?"
# Units belong to the field, not to the missing-value marker.
_ATTACHED_UNIT = r"(?P<unit>[ \t]*(?:个百分点|小时|分钟|万元|千元|万件|万条|%|％|秒|元|万|条|件|次|人))?"
_FIELD_RE = re.compile(r"(?:\{\{" + _FIELD + r"\}\}|\{" + _FIELD + r"\})" + _ATTACHED_UNIT)
_ABSENT = object()
_TABLE_KINDS = frozenset({
    "table", "stats", "matrix", "count", "ranked", "pairs", "pairs_long",
    "fields", "filters", "catalog",
})


def chapter_reference_titles(sections: list[dict]) -> dict[tuple[str, str], int]:
    """Only use configured, chapter-local, body titles; actual numbers come from the renderer."""
    counts: dict[tuple[str, str], int] = {}

    def visit(block: dict):
        if block.get("ledger_only"):
            return
        kind = block.get("type", "table")
        if kind == "row":
            for child in block.get("blocks") or []:
                if isinstance(child, dict):
                    visit(child)
        elif block.get("title") and (kind == "chart" or kind in _TABLE_KINDS):
            key = ("figure" if kind == "chart" or block.get("kind") == "figure" else "table",
                   str(block["title"]))
            counts[key] = counts.get(key, 0) + 1

    for section in sections:
        for block in section.get("blocks") or []:
            if isinstance(block, dict):
                visit(block)
    return counts


def _numbered_resolver(numbering, preview_titles, numbering_enabled):
    from terminator.render.table_section import _number_only

    values, issues = {}, {}

    def substitute(match: re.Match) -> str:
        token = match[0]
        kind = match[1] or match[4]
        mode = match[2] or match[5]
        title = match[3] or match[6]
        label = "图" if kind == "figure" else "表"
        if preview_titles is not None:
            count = preview_titles.get((kind, title), 0)
            if not numbering_enabled:
                reason = "未开启图表编号，请在排版中开启编号或去掉编号引用"
            elif count > 1:
                reason = "同章存在同名%s，请改为唯一标题并更新引用" % label
            elif not count:
                reason = "未找到同章的%s，请核对标题及是否进入正文" % label
            else:
                values[token] = "〔正式生成时编号：%s〕" % title
                return values[token]
        elif numbering is not None and numbering.enabled:
            if numbering.collect_only:
                return token
            if numbering.is_ambiguous(kind, title):
                reason = "同章存在同名%s，请改为唯一标题并更新引用" % label
            else:
                target = numbering.reference(kind, title)
                if target:
                    return _number_only(target) if mode == "no" else target
                reason = "未找到同章的%s，请核对标题及是否进入正文" % label
        else:
            reason = "未开启图表编号，请在排版中开启编号或去掉编号引用"
        values[token] = "〔%s号待核对：%s〕" % (label, title)
        issues[token] = {"ref": title, "reason": reason, "kind": "invalid_reference"}
        return values[token]

    return substitute, values, issues


def numbered_references(text: str, *, numbering=None,
                        preview_titles: dict | None = None, numbering_enabled: bool = False,
                        render_copy=None) -> dict:
    from terminator.render.table_section import _REF_RE

    replace, values, issues = _numbered_resolver(numbering, preview_titles, numbering_enabled)
    if render_copy is None:
        rendered = _REF_RE.sub(replace, text)
    else:
        pieces = []
        cursor = 0
        for match in _REF_RE.finditer(text):
            pieces.extend((render_copy(text[cursor:match.start()]), replace(match)))
            cursor = match.end()
        pieces.append(render_copy(text[cursor:]))
        rendered = "".join(pieces)
    return {"text": rendered, "values": values, "issues": list(issues.values())}


def resolve_finding_text(template: str, data: dict[str, Any], *, metric: str = "", display=None,
                         numbering=None, preview_titles: dict | None = None,
                         numbering_enabled: bool = False, fetched: bool = True) -> dict:
    from terminator.render.table_section import _render_text, format_scalar

    issues: dict[tuple[str, str], dict] = {}
    # Resolve variables only in configured copy, never in a metric value or a referenced title.
    def substitute(match: re.Match) -> str:
        key, fmt = (match[1], match[2]) if match[1] is not None else (match[3], match[4])
        unit = match.group("unit") or ""
        value = path_value(data, key, _ABSENT)
        kind = "invalid_reference"
        if not metric:
            reason = "未绑定指标，请在此条结论中选择提供该字段的指标"
        elif value is _ABSENT:
            if not fetched:
                return "〔待取数〕"
            if not data or data.get("_error"):
                kind, reason = "missing_data", "本期指标没有结果，请检查指标后重新取数"
            else:
                reason = "指标没有此值，请核对字段路径及本期是否存在对应行"
        elif value is None or value == "":
            return "〔本期为空〕" if fetched else "〔待取数〕"
        elif not isinstance(value, (str, int, float)) or isinstance(value, float) and not isfinite(value):
            reason = "不是可显示的单值，请引用具体字段或行"
        elif fmt and (isinstance(value, bool) or not isinstance(value, (int, float))
                      or not format_scalar(value, fmt, display=display, metric=metric)):
            reason = "格式与字段不匹配，请核对数字格式或去掉格式后缀"
        else:
            normalized = "{" + key + (":" + fmt if fmt else "") + "}"
            formatted = _render_text(normalized, data, display=display, metric=metric)
            suffix = unit.strip().replace("％", "%")
            return formatted if suffix and formatted.replace("％", "%").endswith(suffix) else formatted + unit
        issues[(key, reason)] = {"ref": key, "reason": reason, "kind": kind}
        return "〔字段待核对〕"

    refs = numbered_references(template, numbering=numbering, preview_titles=preview_titles,
                               numbering_enabled=numbering_enabled, render_copy=lambda copy: _FIELD_RE.sub(substitute, copy))
    return {"text": refs["text"], "issues": [*issues.values(), *refs["issues"]]}


def finding_preview(block: dict, lookup, *, display=None, fetched: bool,
                    preview_titles: dict, numbering_enabled: bool) -> list[dict]:
    rows = []
    for item in block.get("items") or []:
        if not isinstance(item, dict):
            continue
        metric = str(item.get("metric") or block.get("metric") or "")
        source = item.get("text")
        data = (lookup(metric) or {}) if metric else {}
        data = data if isinstance(data, dict) else {}
        if source is not None:
            if data.get("_finding_notice") and not data.get("text"):
                data = {**data, "text": data["_finding_notice"]}
            row = resolve_finding_text(str(source), data, metric=metric, display=display, fetched=fetched,
                                       preview_titles=preview_titles, numbering_enabled=numbering_enabled)
        else:
            text = data.get("text") or data.get("_finding_notice") or data.get("_error")
            row = {"text": str(text or "待生成指标文本，或在属性中填写结论"), "issues": []}
        rows.append({"metric": metric, "source": source, **row})
    return rows
