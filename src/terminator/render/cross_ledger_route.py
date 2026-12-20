"""Explicit, reversible output routing for long parent/child tables."""
from __future__ import annotations

from collections import Counter
import re

from terminator.config.fact_references import PROSE_SLOTS
from terminator.render.ledger_pages import excel_title_prefix
from terminator.render.ledger_rows import MAX_SHEET_DATA_ROWS

_FIELDS = ("outer", "inner", "count", "share")
_LABELS = ("名称", "子项", "数量", "组内占比（%）")
_FIELD_CONFIG = ("outer_label", "sub_label", "count_label", "share_label")
_SHEET_FORBIDDEN = re.compile(r"[\\/?*:\[\]\x00-\x1f]|^'|'$|^目录\d*$| \(续\d+\)$")


def cross_route(block: dict) -> dict | None:
    route = block.get("cross_ledger")
    if route is None:
        return None
    if (not isinstance(route, dict) or set(route) - {"mode", "limit", "labels", "unit"}
            or block.get("type") != "pairs_long" or block.get("nested")
            or route.get("mode") not in ("both", "ledger")
            or (block.get("ledger_only") is True) != (route["mode"] == "ledger")
            or not isinstance(block.get("metric"), str) or not block["metric"].strip()
            or block.get("ledger_append") or not isinstance(block.get("sub_name", "by_value"), str)
            or not block.get("sub_name", "by_value").strip()):
        raise ValueError("长交叉表的输出位置或指标配置无效")
    name = block.get("ledger_sheet")
    if (not isinstance(name, str) or not name or name != name.strip()
            or excel_title_prefix(name, 31) != name or _SHEET_FORBIDDEN.search(name)):
        raise ValueError("请为长交叉表填写有效且非保留的 Excel 工作表名（最多 31 字符）")
    limit = route.get("limit")
    if limit is not None and (type(limit) is not int or not 1 <= limit <= MAX_SHEET_DATA_ROWS):
        raise ValueError("长交叉表的台账前 N 行需填写有效正整数")
    labels = route.get("labels", {})
    if (not isinstance(labels, dict) or set(labels) - set(_FIELDS)
            or any(not isinstance(v, str) or not v.strip() or len(v) > 80 or not v.isprintable() for v in labels.values())):
        raise ValueError("长交叉表的台账列名须是 80 字内的非空文字")
    unit = route.get("unit")
    if unit is not None and (not isinstance(unit, str) or len(unit) > 20 or unit and not unit.isprintable()):
        raise ValueError("长交叉表的数量单位须是 20 字内的文字")
    return route


def project_cross_rows(data: dict, block: dict, audit=None) -> tuple[list[dict], list[dict]]:
    route = cross_route(block)
    if route is None:
        raise ValueError("没有配置长交叉表的台账去向")
    child = block.get("sub_name", "by_value")
    parents = data.get("buckets")
    if (not isinstance(parents, list) or data.get("_error")
            or data.get("status") in ("failed", "error", "missing_source")):
        raise ValueError("长交叉表未取得指标的父子分组，未改用其他结果集")

    coverage = data.get("nested_bucket_coverage")
    coverage = coverage if isinstance(coverage, dict) else {}
    limited = (data.get("complete") is False or data.get("truncated") is True or data.get("approximate") is True)
    uncertain = False

    def check(meta):
        nonlocal limited, uncertain
        for key in ("sum_other_doc_count", "doc_count_error_upper_bound"):
            value = meta.get(key)
            if type(value) is not int:
                uncertain = True
            elif value:
                limited = True  # A negative ES error bound means unknown accuracy.

    check(coverage)
    limit = route.get("limit")
    returned, rows = 0, []
    for parent in parents:
        child_group = parent.get(child) if isinstance(parent, dict) else None
        batches = child_group.get("buckets") if isinstance(child_group, dict) else None
        if not isinstance(batches, list) or "key" not in parent:
            raise ValueError(f"长交叉表找不到子分组「{child}」；请核对已绑定的分组结果")
        count = parent.get("doc_count")
        if type(count) is not int or count < 0:
            raise ValueError("长交叉表父组数量无效，无法核对组内占比")
        check(child_group)
        for row in batches:
            if not isinstance(row, dict) or "key" not in row or type(row.get("doc_count")) is not int or row["doc_count"] < 0:
                raise ValueError("长交叉表的子组键或数量无效")
            returned += 1
            if limit is not None and len(rows) >= limit:
                continue
            sub_count = row["doc_count"]
            display_key = row.get("key_as_string")
            rows.append({"outer": parent["key"], "inner": row["key"] if display_key is None else display_key,
                         "count": sub_count, "share": round(sub_count / count * 100, 2) if count else None})

    if audit is not None:
        audit.source = f"buckets[].{child}.buckets"
        audit.available = audit.returned = returned
        audit.remaining = returned - len(rows)
        audit.upstream = "limited" if limited else "unknown" if uncertain else "declared"
        audit.limit_note = ("全部返回的父子组合" if limit is None else f"独立前 {limit} 行") + "；不沿用正文截断"
        if limited:
            audit.note("上游分组已截断或有计数误差，只写已返回组合，不代表业务全量")
        elif uncertain:
            audit.note("上游分组覆盖未知，只能确认返回范围，不代表业务全量")
        else:
            audit.note("上游未声明父子桶截断；不推断无分类键或未纳入统计的记录")
    columns = []
    labels = route.get("labels", {})
    for key, cfg_field, default in zip(_FIELDS, _FIELD_CONFIG, _LABELS, strict=True):
        label = str(labels.get(key) or block.get(cfg_field) or default)
        column = {"key": key, "label": label.strip()}
        if key == "count" and (unit := (route.get("unit") or "").strip()):
            column.update(label=f"{label.strip()}（{unit}）", note=f"子组数量单位：{unit}")
        if key == "share":
            column.update(number_display={"kind": "percent", "digits": 2},
                          note="子组数量 ÷ 同一父组返回的数量，父组数量为 0 时留空")
        columns.append(column)
    return columns, rows


def validate_cross_ledger_layout(report: dict, render: dict) -> None:
    """Reject collisions and newly explicit hidden references, without fixing legacy references."""
    from terminator.render.finding_references import chapter_reference_titles
    from terminator.render.table_section import _REF_RE

    def blocks(rows):
        for block in rows:
            if isinstance(block, dict):
                if block.get("type") == "row":
                    yield from blocks(block.get("blocks") or ())
                else:
                    yield block

    template = (render.get("content_templates") or {}).get("sections") or {}
    if not any(block.get("cross_ledger") is not None for section in template.values()
               if isinstance(section, dict) for block in blocks(section.get("blocks") or ())):
        return
    name_key = lambda name: str(name)[:31].casefold()
    names = Counter(
        name_key(sheet.get("sheet_name") or sheet.get("title") or key)
        for key, ledger in (render.get("ledgers") or {}).items() if isinstance(ledger, dict)
        for sheet in ledger.get("sheets") or () if isinstance(sheet, dict)
    )
    checked = []
    for chapter in report.get("chapters") or ():
        sections = [(item, (template.get(str(item.get("id"))) or {}).get("blocks") or ())
                    for item in chapter.get("sections") or ()]
        hidden = {}
        for section, rows in sections:
            for block in blocks(rows):
                if route := cross_route(block):
                    name = name_key(block["ledger_sheet"])
                    names[name] += 1
                    checked.append((name, block["ledger_sheet"]))
                    if route["mode"] == "ledger" and isinstance(block.get("title"), str) and block["title"]:
                        hidden[("figure" if block.get("kind") == "figure" else "table", block["title"])] = (
                            section.get("title") or section.get("id"), block["ledger_sheet"])
                elif block.get("ledger_only") and block.get("ledger_sheet") and block.get("metric"):
                    names[name_key(block["ledger_sheet"])] += 1
        if not hidden:
            continue
        visible = chapter_reference_titles([{"blocks": rows} for _, rows in sections])
        for section, rows in sections:
            for block in blocks(rows):
                if block.get("ledger_only"):
                    continue
                kind = block.get("type", "table")
                copies = [block.get(slot) for slot in PROSE_SLOTS.get(kind, ())]
                if kind not in {"table", "chart", "text", "template", "scope", "summary"}:
                    copies.append(block.get("note"))
                if kind == "scope" and not block.get("text"):
                    copies.append(block.get("empty_text"))
                if kind == "findings":
                    copies.extend(item.get("text") for item in block.get("items") or () if isinstance(item, dict))
                for copy in copies:
                    if not isinstance(copy, str):
                        continue
                    for match in _REF_RE.finditer(copy):
                        target = (match[1] or match[4], match[3] or match[6])
                        if target in hidden:
                            where, sheet = hidden[target]
                            here = section.get("title") or section.get("id")
                            label = "图" if target[0] == "figure" else "表"
                            cause = "同章还有同名目标，不能自动换绑" if visible.get(target) else "目标将不再有正文编号"
                            raise ValueError(f"「{here}」仍引用「{where}」的{label}「{target[1]}」，{cause}。"
                                             f"请保留两处，或先将引用明确改为 Excel 工作表「{sheet}」。")
    for key, name in checked:
        if names[key] > 1:
            raise ValueError(f"长交叉表目标工作表「{name}」重名；请选择新工作表，不会覆盖或静默追加")
