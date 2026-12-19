"""Plan an explicit relocation without changing the worksheet it produces."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import re

from terminator.render.ledger_pages import page_row_limit
from terminator.render.ledger_rows import MAX_SHEET_DATA_ROWS
from terminator.render.table_rows import row_predicate
from terminator.render.xlsx_ledger import section_sheet_positions


_TABLE_OPTIONS = {"rows", "columns", "limit", "limit_unbounded", "row_filter", "table_order", "page_rows"}
_BLOCK_OPTIONS = _TABLE_OPTIONS | {
    "type", "metric", "title", "ledger_only", "ledger_sheet", "ledger_append", "show_limit_note",
    "kind", "note", "verify_with_ledger",
}


def _name(name: str) -> str:
    # The writer compares the physical (potentially truncated) workbook name.
    return name[:31].casefold()


def _settings(block: dict) -> dict:
    if block.get("type") != "table" or block.get("ledger_append") is not True:
        raise ValueError("仅支持普通的仅台账表格")
    if set(block) - _BLOCK_OPTIONS or block.get("kind") not in (None, "", "table"):
        raise ValueError("含专用表格配置，不能无损迁移")
    if block.get("verify_with_ledger"):
        raise ValueError("此块还配置了核对工作表，需先核清绑定")
    name = block["ledger_sheet"]
    if (not isinstance(name, str) or not name or len(name) > 31 or name.strip() != name
            or re.search(r"[\\/?*:\[\]\x00-\x1f]|^'|'$", name)):
        raise ValueError("工作表名称需先调整为有效的 Excel 名称")
    rows, columns = block.get("rows"), block.get("columns")
    if not isinstance(rows, str) or not rows or rows.strip() != rows or not isinstance(columns, list) or not columns:
        raise ValueError("请先明确结果集及导出列")
    converted_columns = []
    for column in columns:
        if not isinstance(column, dict) or column.get("header_hidden"):
            raise ValueError("含隐藏或非普通字段，不能无损迁移")
        key = column.get("key")
        label = column.get("label") or key
        if (not isinstance(key, str) or not key or key.strip() != key or not isinstance(label, str)
                or not label or label.strip() != label):
            raise ValueError("请先明确每列的字段名和列名")
        converted_columns.append({**column, "label": label})
    if not isinstance(block.get("limit_unbounded", False), bool):
        raise ValueError("原有导出范围配置不明确")
    if "limit" in block and (type(block["limit"]) is not int or not 1 <= block["limit"] <= MAX_SHEET_DATA_ROWS):
        raise ValueError("原有导出行数不能无损迁移")
    order = block.get("table_order")
    if order and (not isinstance(order, dict) or set(order) != {"key", "direction"}
                  or not isinstance(order["key"], str) or not order["key"].strip()
                  or order["direction"] not in ("asc", "desc")):
        raise ValueError("原有排序配置不明确")
    if "row_filter" in block:
        row_predicate(block["row_filter"])
    page_row_limit(block)
    return {**{k: block[k] for k in _TABLE_OPTIONS | {"title", "note", "show_limit_note", "kind"} if k in block},
            "sheet_name": name, "columns": converted_columns, "table_display": True}


def _candidates(cfg: dict):
    render = cfg.get("render") or {}
    positions = list(section_sheet_positions(render))
    existing = render.get("ledgers") or {}
    names = Counter(
        _name(str(sheet.get("sheet_name") or sheet.get("title") or key))
        for key, ledger in existing.items() for sheet in ledger.get("sheets") or ()
    )
    names.update(_name(str(block["ledger_sheet"])) for _, _, _, block in positions)
    sections = {str(section.get("id")): str(section.get("title") or section.get("id"))
                for chapter in (cfg.get("report") or {}).get("chapters") or ()
                for section in chapter.get("sections") or ()}
    for i, (section, index, nested, block) in enumerate(positions):
        name = str(block["ledger_sheet"])
        item = {"section": section, "sectionTitle": sections.get(section, section), "index": index,
                "sheet": name, "title": str(block.get("title") or name)}
        settings = None
        try:
            if nested:
                raise ValueError("并排块需先在正文中拆为独立块")
            settings = _settings(block)
            if names[_name(name)] != 1:
                raise ValueError("同名工作表存在追加或冲突，不能拆开迁移")
            if i:
                raise ValueError("为保留工作表顺序，请先迁移上面仍挂在章节的工作表")
        except ValueError as exc:
            item["reason"] = str(exc)
        yield item, settings, block


def ledger_transfer_options(cfg: dict) -> list[dict]:
    return [item for item, _, _ in _candidates(cfg)]


def plan_ledger_transfer(cfg: dict, section: str, index: int) -> tuple[dict, dict]:
    for item, settings, block in _candidates(cfg):
        if item["section"] != section or item["index"] != index:
            continue
        if settings is None or item.get("reason"):
            raise ValueError(item.get("reason") or "工作表不能无损迁移")
        render = deepcopy(cfg["render"])
        ledgers = render.get("ledgers") or {}
        render["ledgers"] = ledgers
        key = item["sheet"]
        n = 2
        while key in ledgers:
            key = f"{item['sheet']}（{n}）"
            n += 1
        settings["migrated_section"] = section
        ledgers[key] = {"metric": block["metric"], "sheets": [deepcopy(settings)]}
        render["content_templates"]["sections"][section]["blocks"].pop(index)
        return render, {**item, "key": key, "metric": block["metric"]}
    raise ValueError("待迁移的工作表已变化，请重新打开台账核对")
