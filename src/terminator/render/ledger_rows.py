"""Independent worksheet range and literal Excel storage semantics."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from terminator.render.table_rows import filter_rows, table_cell

DEFAULT_SHEET_LIMIT = 500
# One row in the physical sheet is reserved for headings.
MAX_SHEET_DATA_ROWS = 1_048_575
_EXCEL_TEXT_LIMIT = 32_767
_FORBIDDEN_TEXT = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]")


@dataclass(frozen=True)
class LedgerRows:
    source: str
    available: int
    rows: list[dict]
    found: bool
    notice: str
    notes: tuple[str, ...]
    returned: int | None
    filtered_rows: list[dict]
    source_rows: list[dict]
    upstream: str
    implicit_limit: bool
    can_expand: bool
    fallback: bool


def _unbounded(block: dict) -> bool:
    value = block.get("limit_unbounded")
    if value is not None and not isinstance(value, bool):
        raise ValueError("limit_unbounded 必须为布尔值")
    return value is True


def _limit(block: dict) -> int:
    raw = block.get("limit", DEFAULT_SHEET_LIMIT)
    if type(raw) is int or isinstance(raw, str) and raw.strip().isdigit() and len(raw.strip()) <= 7:
        try:
            value = int(raw)
        except ValueError:
            value = 0
    else:
        value = 0
    if not 1 <= value <= MAX_SHEET_DATA_ROWS:
        raise ValueError(f"工作表导出前 N 行必须为 1 至 {MAX_SHEET_DATA_ROWS} 的整数")
    return value


def _available(data: dict, name: str, strict: bool):
    if name:
        selected = table_cell(data, name)
        if selected is not None:
            return name, selected, ()
        if not strict and "." not in name:
            for key in ("items", "rows"):
                if data.get(key):
                    return key, data[key], (f"配置行集 {name} 不存在，沿用既有回退到 {key}",)
        return name, None, (f"找不到配置行集 {name}，未换用其他结果集",)
    for key in ("items", "rows"):
        value = data.get(key)
        if value:
            return key, value, ()
    for key in ("items", "rows"):
        value = data.get(key)
        if value is not None:
            return key, value, ()
    return "items / rows", None, ("找不到可用的默认结果集",)


def select_ledger_rows(data: dict[str, Any], block: dict[str, Any]) -> LedgerRows:
    raw_source = block.get("rows")
    if raw_source is not None and not isinstance(raw_source, str):
        raise ValueError("台账取数来源必须是结果集字段名")
    show_all = _unbounded(block)
    strict = show_all or block.get("strict_row_source") is True or "row_filter" in block
    key, picked, notes = _available(data, (raw_source or "").strip(), strict)
    found = picked is not None
    incomplete = (data.get("complete") is False or data.get("approximate") is True
                  or data.get("truncated") is True or data.get("status") in ("failed", "error", "incomplete", "missing_source"))
    fallback = found and bool(raw_source and raw_source.strip() != key)
    coverage = data.get("rowset_coverage")
    coverage = coverage.get(key) if isinstance(coverage, dict) else None
    raw_detail = key == "detail_rows" and isinstance(data.get("detail_scope_rows"), list)
    limited_source = coverage == "limited" or raw_detail and coverage in ("denied", "unavailable")
    if raw_detail and data["detail_scope_rows"]:
        detail_note = data["detail_scope_rows"][0].get("reason")
        if detail_note:
            notes += (detail_note,)
    upstream = ("limited" if incomplete or limited_source else
                "declared" if (raw_detail and coverage == "complete"
                               or data.get("complete") is True and data.get("approximate") is False) else "unknown")
    if block.get("nested") and show_all:
        raise ValueError("嵌套工作表请保留原外层范围，不支持导出该结果集的所有返回行")
    if not found:
        source_rows = []
    elif isinstance(picked, dict):
        source_rows = [{"key": label, "count": value} for label, value in picked.items()]
    elif isinstance(picked, (list, tuple)):
        source_rows = [row for row in picked if isinstance(row, dict)]
        if show_all and len(source_rows) != len(picked):
            raise ValueError(f"结果集「{key}」包含不能导出的非数据行")
        if len(source_rows) != len(picked):
            notes += ("结果集中的非数据行未写入",)
    else:
        raise ValueError(f"结果集「{key}」不是可写入工作表的行列表")
    returned = len(picked) if found else None
    all_data_rows = returned == len(source_rows)
    raw_rows = source_rows
    if "row_filter" in block:
        source_rows = filter_rows(source_rows, block["row_filter"])
    count = len(source_rows)
    if show_all:
        if not found:
            raise ValueError(f"未找到结果集「{key}」，没有换用其他结果集")
        if incomplete:
            raise ValueError(f"结果集「{key}」的指标声明为截断或近似，不能导出全部返回行；请调整指标上限或改选前 N 行")
        notice = ("全部返回行；源指标声明结果完整" if upstream == "declared" else
                  "全部返回行；上游只返回部分结果，不代表业务全量" if limited_source else
                  "全部返回行；未能证实源指标覆盖了所有业务记录")
        return LedgerRows(key, count, source_rows, found, notice, notes, returned,
                          source_rows, raw_rows, upstream, False, False, fallback)
    limit = _limit(block)
    notice = f"最多 {limit} 行" if found else "未读取到结果集，保留空表"
    if incomplete or limited_source:
        notice += "；上游结果已截断、近似或不完整，不代表业务全量"
    implicit = "limit" not in block
    if found and count > limit and implicit:
        notice += "（未设范围，沿用旧版默认）"
    return LedgerRows(key, count, source_rows[:limit], found, notice, notes, returned,
                      source_rows, raw_rows, upstream, implicit, found and not fallback and not incomplete
                      and all_data_rows and count > limit, fallback)


def excel_value(value: Any) -> Any:
    """Choose the actual stored value; preserve existing typed dates and exact identifiers."""
    if value is None:
        return ""
    if type(value) is int and abs(value) >= 10**15:
        # Excel's numeric cells retain only 15 significant decimal digits.
        return str(value)
    if isinstance(value, (datetime, time)) and value.tzinfo is not None:
        # The workbook has no timezone-aware scalar. Keep a readable exact text
        # instead of removing the offset from this source value.
        return value.isoformat()
    if isinstance(value, (date, time, timedelta, str, int, float, bool)):
        return value
    return str(value)


def write_excel_row(sheet, index: int, values) -> None:
    if not 1 <= index <= MAX_SHEET_DATA_ROWS + 1:
        raise ValueError("工作表超出 Excel 行数上限，请重新划分工作表")
    prepared = [excel_value(value) for value in values]
    for value in prepared:
        if isinstance(value, str) and (len(value) > _EXCEL_TEXT_LIMIT or _FORBIDDEN_TEXT.search(value)):
            raise ValueError("工作表有超出 Excel 单格长度或包含不支持控制字符的文本")
    for i, value in enumerate(prepared, 1):
        cell = sheet.cell(row=index, column=i, value=value)
        if isinstance(value, str):
            # Do not let the writer infer either a formula or an Excel error
            # code from a literal string originating in a dataset.
            cell.data_type = "s"
