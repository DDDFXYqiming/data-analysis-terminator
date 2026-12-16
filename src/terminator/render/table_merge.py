"""正文表格「合并相邻同值」的运行区段计算（issue #324）。

只算展示层的合并范围，不改任何数据行：
- 显式勾选的合并列按从左到右构成分组层级，后者以前者的原值为父组；
- 只合并连续、同父组、同原值的行；空值（None / 空白）不合并；
- 小计/总计行作断点：带 row_type= subtotal / total 的行，或任一单元格文本
  恰为「小计 / 总计 / 合计 / 共计」的行，自身不参与合并，并终止当前区段；
- 筛选、排序、限行之后再算，导出仍是原有明细行数。
"""
from __future__ import annotations

from typing import Any

BREAK_ROW_TYPES = {"subtotal", "total", "小计", "总计", "合计", "共计"}
BREAK_TEXTS = {"小计", "总计", "合计", "共计"}


def is_break_row(row: Any) -> bool:
    if not isinstance(row, dict):
        return False
    row_type = row.get("row_type")
    if isinstance(row_type, str) and row_type.strip():
        return row_type.strip().lower() in {t.lower() for t in BREAK_ROW_TYPES}
    for value in row.values():
        if isinstance(value, str) and value.strip() in BREAK_TEXTS:
            return True
    return False


def _cell(row: Any, key: str) -> Any:
    if not isinstance(row, dict):
        return None
    if key in row:
        return row[key]
    current: Any = row
    for part in key.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def merge_spans(
    rows: list[Any],
    keys: list[str],
    get_cell=None,
) -> dict[str, dict[int, int]]:
    """按列返回 {列 key: {起始行: 跨行数}}，只收录跨 ≥2 行的区段。

    keys 顺序即分组层级（父级在前）。get_cell(row, key) 缺省用 _cell。
    """
    pick = get_cell or _cell
    out: dict[str, dict[int, int]] = {}
    for index, key in enumerate(keys):
        parent_keys = keys[:index]
        spans: dict[int, int] = {}
        start = -1
        length = 0
        prev: Any = None
        parent_prev: tuple = ()
        for row_index, row in enumerate(rows):
            if is_break_row(row):
                if length > 1:
                    spans[start] = length
                start, length = -1, 0
                continue
            value = pick(row, key)
            parent = tuple(pick(row, pk) for pk in parent_keys)
            if _empty(value):
                if length > 1:
                    spans[start] = length
                start, length = -1, 0
                continue
            if length and value == prev and parent == parent_prev:
                length += 1
                continue
            if length > 1:
                spans[start] = length
            start, length, prev, parent_prev = row_index, 1, value, parent
        if length > 1:
            spans[start] = length
        if spans:
            out[key] = spans
    return out
