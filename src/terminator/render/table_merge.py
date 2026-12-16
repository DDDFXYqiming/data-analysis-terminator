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

from terminator.render.table_rows import table_cell

BREAK_TEXTS = {"小计", "总计", "合计", "共计"}
BREAK_ROW_TYPES = BREAK_TEXTS | {"subtotal", "total"}


def is_break_row(row: dict) -> bool:
    row_type = row.get("row_type")
    if isinstance(row_type, str) and row_type.strip().lower() in BREAK_ROW_TYPES:
        return True
    return any(isinstance(value, str) and value.strip() in BREAK_TEXTS for value in row.values())


def merge_spans(rows: list[dict], keys: list[str]) -> dict[str, dict[int, int]]:
    spans: dict[str, dict[int, int]] = {}
    previous: dict[str, Any] = {}
    starts: dict[str, int] = {}
    for index, row in enumerate(rows):
        if is_break_row(row):
            previous.clear()
            continue
        same_group = True
        for key in keys:
            value = table_cell(row, key)
            same_group = (
                same_group and key in previous and previous[key] == value
                and isinstance(value, bool) == isinstance(previous[key], bool)
            )
            if not same_group or value is None or (isinstance(value, str) and not value.strip()):
                starts[key] = index
            else:
                start = starts[key]
                spans.setdefault(key, {})[start] = index - start + 1
            previous[key] = value
    return spans


def parse_merges(raw: Any, rows: int, columns: int) -> tuple[tuple[tuple[int, int], ...], ...]:
    if not isinstance(raw, list):
        return ()
    result = []
    for runs in raw[:columns]:
        accepted = []
        end = 0
        if isinstance(runs, list):
            for run in runs:
                if not isinstance(run, list) or len(run) != 2:
                    continue
                start, span = run
                if type(start) is int and type(span) is int and start >= end and span >= 2 and start + span <= rows:
                    accepted.append((start, span))
                    end = start + span
        result.append(tuple(accepted))
    return tuple(result)
