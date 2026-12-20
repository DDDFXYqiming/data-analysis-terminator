"""Resolve configured finding copy without changing the saved templates or guessing a metric."""
from __future__ import annotations

import re
from math import isfinite
from typing import Any

from terminator.config.fact_references import FINDING_FIELDS, parts
from terminator.render.authored_claims import manual_claims
from terminator.render.table_rows import path_value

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


def resolve_fact_fields(copy: str, pattern: re.Pattern, lookup, *, default_metric: str = "",
                        default_data: dict | None = None, display=None, fetched: bool = True,
                        overview: bool = False, render_literals=None, render_value=None, bind_field=None) -> dict:
    from terminator.render.table_section import _render_text, format_scalar

    issues: dict[tuple[str, str, str], dict] = {}

    def substitute(match: re.Match) -> str:
        def publish(text):
            return bind_field(match[0], text) if bind_field else text

        explicit, key, fmt = parts(match)
        metric = explicit or default_metric
        if explicit:
            result = lookup(explicit) if lookup else None
        else:
            result = default_data
        result = result if isinstance(result, dict) else {}
        unit = match.group("unit") or ""
        value = path_value(result, key, _ABSENT)
        kind = "invalid_reference"
        if not metric:
            reason = "未绑定指标，请在此条结论中选择提供该字段的指标"
        elif explicit and (any(part.startswith("_") for part in key.split(".")) or key == "text"):
            reason = "跨指标只能引用公开的数据字段；模型解读请单独绑定"
        elif value is _ABSENT:
            if not fetched:
                return publish("〔待取数〕")
            if not result or result.get("_error"):
                kind, reason = "missing_data", "本期指标没有结果，请核对指标或重新取数"
            else:
                reason = "指标没有此值，请核对字段路径及本期是否存在对应行"
        elif value is None or value == "":
            return publish("〔本期为空〕" if fetched else "〔待取数〕")
        elif not isinstance(value, (str, int, float)) or isinstance(value, float) and not isfinite(value):
            reason = "不是可显示的单值，请引用具体字段或行"
        elif fmt and (isinstance(value, bool) or not isinstance(value, (int, float))
                      or not format_scalar(value, fmt, display=display, metric=metric)):
            reason = "格式与字段不匹配，请核对数字格式或去掉格式后缀"
        else:
            # Preserve the existing precision of legacy unformatted overview values.
            if overview and isinstance(value, float) and not fmt:
                formatted = f"{value:,.12g}"
            else:
                normalized = "{value" + (":" + fmt if fmt else "") + "}"
                formatted = _render_text(normalized, {"value": value}, display=display, metric=metric)
            suffix = unit.strip().replace("％", "%")
            shown = formatted if suffix and formatted.replace("％", "%").endswith(suffix) else formatted + unit
            return publish(render_value(key, shown) if render_value else shown)
        issue = {"ref": key, "reason": reason, "kind": kind}
        if explicit:
            issue["metric"] = explicit
        issues[(metric, key, reason)] = issue
        return publish("待核对" if overview else "〔字段待核对〕")

    if render_literals is None:
        text = pattern.sub(substitute, copy)
    else:
        rendered = []
        cursor = 0
        for match in pattern.finditer(copy):
            rendered.extend((render_literals(copy[cursor:match.start()]), substitute(match)))
            cursor = match.end()
        rendered.append(render_literals(copy[cursor:]))
        text = "".join(rendered)
    return {"text": text, "issues": list(issues.values())}


def resolve_finding_text(template: str, data: dict[str, Any], *, metric: str = "", display=None,
                         numbering=None, preview_titles: dict | None = None,
                         numbering_enabled: bool = False, fetched: bool = True,
                         lookup=None, render_value=None, bind_field=None) -> dict:
    issues = {}

    def render_copy(copy: str) -> str:
        resolved = resolve_fact_fields(copy, FINDING_FIELDS, lookup, default_metric=metric,
                                       default_data=data, display=display, fetched=fetched, render_value=render_value, bind_field=bind_field)
        for issue in resolved["issues"]:
            issues[(issue.get("metric"), issue["ref"], issue["reason"])] = issue
        return resolved["text"]

    refs = numbered_references(template, numbering=numbering, preview_titles=preview_titles,
                               numbering_enabled=numbering_enabled, render_copy=render_copy)
    return {"text": refs["text"], "issues": [*issues.values(), *refs["issues"]]}

def review_finding_item(source: str | None, data: dict, **options) -> tuple[dict, bool]:
    """Audit only authored template text; report model use by the resolved slot, not by matching its prose."""
    from terminator.render.table_section import _REF_RE

    used_explanation = False
    from_model = data.get("_finding_status") == "complete"

    def value(key, shown):
        nonlocal used_explanation
        if key == "text" and shown.strip():
            used_explanation = True
            if from_model:
                return shown.rstrip() + "〔模型解读待核对〕"
        return shown

    if not data.get("text") and data.get("_finding_notice"):
        data = {**data, "text": data["_finding_notice"]}
    if source is None:
        result = {"text": value("text", str(data.get("text") or "")).strip(), "issues": []}
        manual = []
    else:
        result = resolve_finding_text(source, data, render_value=value, **options)
        result["text"] = result["text"].strip()
        manual = manual_claims(_REF_RE.sub(" ", source), FINDING_FIELDS, scope="finding")
    if used_explanation and from_model:
        result["issues"].append({"kind": "manual_review", "ref": "模型解读", "category": "model",
                                 "reason": "模型已生成解读；统计期间、分母、排名和原因仍需人工核对"})
    if manual:
        result["issues"].extend(manual)
        result["text"] += "〔手写内容待核对〕"
    return result, used_explanation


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
        row, _ = review_finding_item(str(source) if source is not None else None, data,
                                     metric=metric, display=display, fetched=fetched,
                                     preview_titles=preview_titles, numbering_enabled=numbering_enabled,
                                     lookup=lookup)
        if source is None and not row["text"]:
            row["text"] = str(data.get("_error") or "待生成指标文本，或在属性中填写结论")
        rows.append({"metric": metric, "source": source, **row})
    return rows
