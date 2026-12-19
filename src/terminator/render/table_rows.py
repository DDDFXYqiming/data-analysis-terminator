"""正文表格和普通台账工作表的原始行条件，不改变指标或计算口径。"""
from __future__ import annotations

import operator
import re
from collections.abc import Callable, Iterable
from decimal import Decimal, InvalidOperation
from typing import Any

_COMPARISONS = {"gt": operator.gt, "gte": operator.ge, "lt": operator.lt, "lte": operator.le}


def split_table_row(line: str) -> list[str]:
    raw = line.strip().removeprefix("|").removesuffix("|")
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", raw)]


def path_value(row: Any, key: str, default: Any = None) -> Any:
    current = row
    for part in key.split("."):
        if isinstance(current, dict):
            current = current.get(part, default)
        elif isinstance(current, (list, tuple)) and part.isdigit():
            try:
                index = int(part)
            except ValueError:
                return default
            current = current[index] if index < len(current) else default
        else:
            return default
    return current


def table_cell(row: dict, key: str) -> Any:
    return row[key] if key in row else path_value(row, key)


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def row_predicate(rule: Any) -> Callable[[dict], bool]:
    """先校验整条配置，即使没有任何数据，也不能把配置错误伪装成空表。"""
    if not isinstance(rule, dict) or set(rule) != {"key", "op", "value"}:
        raise ValueError("row_filter 需要且只接受 key、op、value 三项")
    key, op, target = rule["key"], rule["op"], rule["value"]
    if not isinstance(key, str) or not key.strip() or key != key.strip():
        raise ValueError("row_filter.key 必须是非空列名，首尾不能有空格")
    if op == "contains":
        if not isinstance(target, str) or not target.strip():
            raise ValueError("row_filter.contains 的 value 必须是非空文本")

        def contains(row: dict) -> bool:
            cell = table_cell(row, key)
            return isinstance(cell, str) and target in cell

        return contains
    if not isinstance(op, str) or op not in _COMPARISONS:
        raise ValueError("row_filter.op 仅支持 gt、gte、lt、lte 和 contains")
    compare = _COMPARISONS[op]
    threshold = _number(target)
    if threshold is None:
        raise ValueError("row_filter.value 必须是有限数值，请用 40 表示 share_pct 的 40%")

    def matches(row: dict) -> bool:
        number = _number(table_cell(row, key))
        return number is not None and compare(number, threshold)

    return matches


def filter_rows(rows: Iterable[Any], rule: Any) -> list[dict]:
    matches = row_predicate(rule)
    return [row for row in rows if isinstance(row, dict) and matches(row)]


def order_table_rows(rows: list[dict], block: dict) -> list[dict]:
    """Stable numeric / text ordering. Missing values always come last."""
    order = block.get("table_order")
    if not isinstance(order, dict) or not order.get("key"):
        return rows
    key = order["key"]
    values, missing = [], []
    for row in rows:
        value = table_cell(row, key)
        if value is None or value == "":
            missing.append(row)
            continue
        number = _number(value)
        values.append(((0, number) if number is not None else (1, str(value)), row))
    values.sort(key=lambda item: item[0], reverse=order.get("direction") == "desc")
    return [row for _, row in values] + missing
