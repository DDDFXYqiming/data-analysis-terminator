"""Split a selected ordinary ledger row set into logical worksheets."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from math import isfinite
import re
from typing import Any

from terminator.render.ledger_pages import excel_title_prefix
from terminator.render.table_rows import path_value

MAX_LEDGER_GROUPS = 200
_MISSING = object()
_BAD_TITLE = re.compile(r"[\\/*?:\[\]\x00-\x1f\x7f]")


def grouping_key(block: dict) -> str | None:
    if "group_by" not in block:
        return None
    key = block["group_by"]
    if (not isinstance(key, str) or not key or len(key) > 160 or key.strip() != key
            or key not in [c.get("key") for c in block.get("columns") or [] if isinstance(c, dict)]):
        raise ValueError("拆表字段必须是该工作表已明确选择的一列")
    if block.get("nested") or block.get("table_display") is True or block.get("ledger_only"):
        raise ValueError("当前仅支持脱离正文的普通工作表按列拆分")
    return key


def group_field_label(block: dict, key: str) -> str:
    return str(next((c.get("label") for c in block["columns"] if c.get("key") == key), "") or key)


@dataclass
class LedgerGroup:
    label: str
    value_type: str
    rows: list[dict] = field(default_factory=list)


def _key_and_label(value: Any):
    # Separate types whose Excel sheet-title display can coincide.
    if value is _MISSING:
        return (5, ""), "缺少字段", "缺键"
    if value is None or isinstance(value, str) and not value.strip():
        return (4, ""), "空值", "空值"
    if type(value) is bool:
        return (0, int(value)), "是" if value else "否", "布尔"
    if type(value) is int or isinstance(value, float) and isfinite(value):
        number = Decimal(str(value))
        label = str(int(number)) if number == number.to_integral_value() else str(number.normalize())
        return (1, number), label, "数值"
    if isinstance(value, (date, datetime)):
        label = value.isoformat()
        return (2, label), label, "日期"
    if isinstance(value, str):
        return (3, value.casefold(), value), value, "文本"
    raise ValueError("拆表字段含有空值以外的非标量或无效数值，无法可靠分组")


def split_groups(rows: list[dict], key: str) -> list[LedgerGroup]:
    groups: dict[tuple, LedgerGroup] = {}
    for row in rows:
        value = row[key] if key in row else path_value(row, key, _MISSING)
        identity, label, value_type = _key_and_label(value)
        if identity not in groups:
            if len(groups) == MAX_LEDGER_GROUPS:
                raise ValueError(f"实际拆表超过 {MAX_LEDGER_GROUPS} 组，请先缩小行筛选或改用低基数列；没有部分导出")
            groups[identity] = LedgerGroup(label, value_type)
        groups[identity].rows.append(row)
    if groups and all(item.value_type == "缺键" for item in groups.values()):
        raise ValueError("选定的行中都没有这个拆表字段；请核对结果集和字段")
    return [groups[key] for key in sorted(groups)]


def group_caption(group: LedgerGroup) -> str:
    if group.value_type in ("空值", "缺键"):
        return group.label
    # Keep directory/preview bounded; the original selected values still live in the cells.
    text = " ".join(group.label.split())
    return f"{group.value_type}「{text[:64]}{'…' if len(text) > 64 else ''}」"


def _clip(text: str, budget: int) -> str:
    return excel_title_prefix(text, budget).strip().strip("'")


def _safe(text: str) -> str:
    return _BAD_TITLE.sub("_", text).strip().strip("'")


def group_titles(prefix: str, groups: list[LedgerGroup], reserved: set[str]) -> list[str]:
    """Reserve already-planned business names before assigning any physical worksheet titles."""
    titles = []
    prefix = _safe(prefix) or "工作表"
    for group in groups:
        value = _safe(group.label) or "文本值"
        n = 1
        while True:
            suffix = f" ({n})" if n > 1 else ""
            label = _clip(value, 31 - len(suffix) - 3 - 1)
            available = 31 - len(suffix) - 3 - len(label.encode("utf-16-le")) // 2
            name = f"{_clip(prefix, available) or '表'} · {label}{suffix}"
            if name.casefold() not in reserved:
                reserved.add(name.casefold())
                titles.append(name)
                break
            n += 1
    return titles
