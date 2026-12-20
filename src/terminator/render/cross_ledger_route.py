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
SHEET_REF = re.compile(r"\{sheet_ref:([0-9a-f]{32})\}")
_SHEET_REF_ID = re.compile(r"[0-9a-f]{32}")
_SHEET_FORBIDDEN = re.compile(r"[\\/?*:\[\]\x00-\x1f]|^'|'$|^目录\d*$| \(续\d+\)$")


def valid_routed_sheet(name: object) -> bool:
    return (isinstance(name, str) and bool(name) and name == name.strip()
            and excel_title_prefix(name, 31) == name and not _SHEET_FORBIDDEN.search(name))


def cross_route(block: dict) -> dict | None:
    route = block.get("cross_ledger")
    if route is None:
        return None
    if (not isinstance(route, dict) or set(route) - {"mode", "limit", "labels", "unit"}
            or block.get("type") not in ("pairs", "pairs_long") or block.get("nested")
            or route.get("mode") not in ("both", "ledger")
            or (block.get("ledger_only") is True) != (route["mode"] == "ledger")
            or not isinstance(block.get("metric"), str) or not block["metric"].strip()
            or block.get("ledger_append") or not isinstance(block.get("sub_name", "by_value"), str)
            or not block.get("sub_name", "by_value").strip()):
        raise ValueError("长交叉表的输出位置或指标配置无效")
    name = block.get("ledger_sheet")
    if not valid_routed_sheet(name):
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


def output_blocks(rows):
    for block in rows:
        if isinstance(block, dict):
            if block.get("type") == "row":
                if not block.get("ledger_only"):
                    yield from output_blocks(block.get("blocks") or ())
            else:
                yield block


def output_sections(report, render):
    template = (render.get("content_templates") or {}).get("sections") or {}
    for chapter in report.get("chapters") or ():
        yield chapter, [
            (section, list(output_blocks((template.get(str(section.get("id"))) or {}).get("blocks") or ())))
            for section in chapter.get("sections") or ()
        ]


def evidence_sheet_names(blocks, lookup=None, *, selected=None):
    """Resolve only a unique, deliverable generated sheet; never infer from prose."""
    from terminator.render.chart_ledger_route import chart_sheet, verify_chart_sheet
    from terminator.render.ledger_rows import select_ledger_rows

    targets, seen, duplicate = {}, set(), set()
    for block in blocks:
        identity = block.get("delivery_sheet_ref_id")
        if not isinstance(identity, str) or not _SHEET_REF_ID.fullmatch(identity) or selected is not None and identity not in selected:
            continue
        if identity in seen:
            duplicate.add(identity)
        seen.add(identity)
        if block.get("delivery_mode") not in ("both", "ledger"):
            continue
        try:
            cross, chart, plain = cross_route(block), chart_sheet(block), plain_sheet(block)
            if not (cross or chart or plain):
                continue
            if lookup:
                data = lookup(block["metric"])
                if not isinstance(data, dict) or not data or data.get("_error"):
                    continue
                if chart:
                    verify_chart_sheet(data, chart)
                rows = project_cross_rows(data, block)[1] if cross else select_ledger_rows(data, chart or plain).rows
                if not rows:
                    continue
            targets[identity] = block["ledger_sheet"]
        except (KeyError, ValueError, TypeError):
            continue
    return {key: name for key, name in targets.items() if key not in duplicate}


def evidence_sheets(sections, lookup=None, *, selected=None):
    return evidence_sheet_names((block for section in sections.values() if isinstance(section, dict)
                                 for block in output_blocks(section.get("blocks") or ())), lookup, selected=selected)


def evidence_sheet_refs(block):
    if block.get("type") == "evidence_paragraphs" and not block.get("ledger_only"):
        from terminator.render.evidence_paragraphs import _REFERENCE_SLOTS

        for slot in _REFERENCE_SLOTS:
            source = block.get(slot)
            if isinstance(source, str):
                yield from (match[1] for match in SHEET_REF.finditer(source))


def configured_number_refs(block):
    if block.get("ledger_only"):
        return
    from terminator.render.table_section import _REF_RE

    kind = block.get("type", "table")
    copies = [block.get(slot) for slot in PROSE_SLOTS.get(kind, ())]
    if kind not in {"table", "chart"}:
        copies.extend(block.get(slot) for slot in ("lead", "note", "tail"))
    if kind == "scope":
        copies.append(block.get("empty_text"))
    if kind == "evidence_paragraphs":
        from terminator.render.evidence_paragraphs import _REFERENCE_SLOTS

        copies.extend(block.get(slot) for slot in _REFERENCE_SLOTS)
    if kind == "findings":
        copies.extend(item.get("text") for item in block.get("items") or () if isinstance(item, dict))
    for copy in copies:
        if isinstance(copy, str):
            for match in _REF_RE.finditer(copy):
                yield (match[1] or match[4], (match[3] or match[6]).strip())


def _reference_state(report, render):
    from terminator.render.finding_references import chapter_reference_titles

    return {
        str(chapter.get("id")): (
            chapter_reference_titles([{"blocks": rows} for _, rows in sections]),
            [(section.get("title") or section.get("id"), key)
             for section, rows in sections for block in rows for key in configured_number_refs(block)],
        )
        for chapter, sections in output_sections(report, render)
    }


def validate_number_reference_changes(report, render, next_report, next_render) -> None:
    """Block newly lost/ambiguous configured title references, not old unrelated damage."""
    before = _reference_state(report, render)
    for chapter, (titles, refs) in _reference_state(next_report, next_render).items():
        old, _ = before.get(chapter, ({}, []))
        for where, key in refs:
            if old.get(key) == 1 and titles.get(key) != 1:
                label = "图" if key[0] == "figure" else "表"
                cause = "出现同名对象" if titles.get(key) else "原对象不再有正文编号"
                raise ValueError(f"「{where}」仍引用{label}「{key[1]}」，{cause}。"
                                 "请先改写编号引用、隐藏对应导语，或保留正文对象。")


def plain_sheet(block: dict) -> dict | None:
    if block.get("type") not in {"table", "catalog"} or block.get("delivery_mode") not in ("both", "ledger"):
        return None
    if any(block.get(k) for k in ("nested", "table_view", "table_rank_window", "province_column", "business_rank", "business_sample_id")):
        raise ValueError("此表含专用汇总或展示配置；请从明确的原始行集新建普通独立台账")
    if (block.get("ledger_only") is True) != (block["delivery_mode"] == "ledger") or block.get("ledger_append"):
        raise ValueError("正文表数据去向与正文状态不一致")
    rows = block.get("rows")
    if not isinstance(rows, str) or not rows or rows != rows.strip() or rows.startswith("_"):
        raise ValueError("请先绑定明确的表格结果行集")
    columns = block.get("columns")
    if not isinstance(columns, list) or not columns or any(
            not isinstance(col, dict) or not isinstance(col.get("key"), str)
            or not col["key"].strip() or col["key"].startswith("_") for col in columns):
        raise ValueError("请先选择要写入台账的表列")
    if not isinstance(block.get("metric"), str) or not block["metric"].strip() or not valid_routed_sheet(block.get("ledger_sheet")):
        raise ValueError("请先选择指标以及有效且非保留的 Excel 工作表名")
    return {"rows": rows, "columns": columns, "strict_row_source": True, "limit_unbounded": True}


def validate_cross_ledger_layout(report: dict, render: dict) -> None:
    """Reject collisions and newly explicit hidden references without fixing legacy ones."""
    from terminator.render.chart_ledger_route import chart_sheet
    from terminator.render.finding_references import chapter_reference_titles

    name_key = lambda name: str(name)[:31].casefold()
    names = Counter(
        name_key(sheet.get("sheet_name") or sheet.get("title") or key)
        for key, ledger in (render.get("ledgers") or {}).items() if isinstance(ledger, dict)
        for sheet in ledger.get("sheets") or () if isinstance(sheet, dict)
    )
    checked = []
    for _, sections in output_sections(report, render):
        hidden = {}
        for section, rows in sections:
            for block in rows:
                kind = block.get("type", "table")
                mode = block.get("delivery_mode")
                if mode is not None and mode not in ("both", "ledger", "hidden"):
                    raise ValueError("无效的内容块输出位置")
                if mode == "hidden" and block.get("ledger_only") is not True:
                    raise ValueError("暂不输出的内容块还在正文中")
                routed = mode != "hidden" and (cross_route(block) or chart_sheet(block) or plain_sheet(block))
                if mode in {"both", "ledger"} and not routed:
                    raise ValueError("该块无法根据绑定生成台账数据；请保留正文或改用明确行集的独立台账")
                sheet = block.get("ledger_sheet")
                if routed:
                    names[name_key(sheet)] += 1
                    checked.append((name_key(sheet), sheet, kind))
                elif mode != "hidden" and block.get("ledger_only") and sheet and block.get("metric"):
                    names[name_key(sheet)] += 1
                if (routed and block.get("ledger_only") or mode == "hidden") and block.get("title"):
                    # Determine the kind using the same configured-title logic as numbering.
                    target = chapter_reference_titles([{"blocks": [{**block, "ledger_only": False}]}])
                    for key in target:
                        hidden[key] = (section.get("title") or section.get("id"), sheet if routed else None)
        if not hidden:
            continue
        visible = chapter_reference_titles([{"blocks": rows} for _, rows in sections])
        for section, rows in sections:
            for block in rows:
                for key in configured_number_refs(block):
                    if key not in hidden:
                        continue
                    where, sheet = hidden[key]
                    here = section.get("title") or section.get("id")
                    label = "图" if key[0] == "figure" else "表"
                    cause = "同章还有同名目标，不能自动换绑" if visible.get(key) else "目标将不再有正文编号"
                    remedy = f"请保留正文，或先将引用明确改为 Excel 工作表「{sheet}」。" if sheet else "请先改写或隐藏引用该编号的文字。"
                    raise ValueError(f"「{here}」仍引用「{where}」的{label}「{key[1]}」，{cause}。{remedy}")
    sections = [section for _, items in output_sections(report, render) for section in items]
    sheets = evidence_sheet_names(block for _, rows in sections for block in rows)
    for section, blocks in sections:
        for block in blocks:
            if any(identity not in sheets for identity in evidence_sheet_refs(block)):
                raise ValueError(f"「{section.get('title') or section.get('id')}」逐项说明的 Excel 引用已失效或目标不唯一；"
                                 "请在交付去向核对、重新绑定或暂停关联说明。")
    for key, name, kind in checked:
        if names[key] > 1:
            label = "长交叉表" if kind in ("pairs", "pairs_long") else ""
            raise ValueError(f"{label}目标工作表「{name}」重名；请选择新工作表，不会覆盖或静默追加")
