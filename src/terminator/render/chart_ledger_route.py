"""Route an ordinary chart's explicitly bound data to a native worksheet."""

from __future__ import annotations

import math
import re

from terminator.render.cross_ledger_route import valid_routed_sheet
from terminator.render.long_series import line_series_field

_FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,95}", re.ASCII)
_SHAPES = {"bar", "barh", "line", "area", "pie"}


def chart_sheet(block: dict) -> dict | None:
    """Only use the chart's flat result and explicitly selected columns."""
    if block.get("type") != "chart" or block.get("delivery_mode") not in ("both", "ledger"):
        return None
    chart_type = block.get("chart_type", "bar")
    if not isinstance(chart_type, str) or chart_type not in _SHAPES or block.get("nested") or not isinstance(block.get("metric"), str) or not block["metric"].strip():
        raise ValueError("图表数据去向仅支持有指标的普通柱形、折线、面积或饼图")
    if (block.get("ledger_only") is True) != (block["delivery_mode"] == "ledger") or block.get("ledger_append"):
        raise ValueError("图表数据去向与正文状态不一致")
    name = block.get("ledger_sheet")
    if not valid_routed_sheet(name):
        raise ValueError("请为图表数据填写有效且非保留的 Excel 工作表名（最多 31 字符）")
    rows, label, values = (block.get(key) for key in ("rows", "label", "value"))
    values = values.split(",") if isinstance(values, str) else values
    options = block.get("chart_options") or {}
    if not isinstance(options, dict):
        raise ValueError("图表配置不是有效的普通图形")
    series = options.get("series_field")
    if chart_type == "line":
        series, problem = line_series_field(series, block.get("group"))
        if problem:
            raise ValueError(problem)
    elif block.get("group") or (series and chart_type not in ("bar", "barh")):
        raise ValueError("请先把原有的分组配置换成明确的系列字段，再保留图表数据")
    if options.get("numerator") or options.get("denominator"):
        raise ValueError("涉及图形专用换算，请用同一指标的明确行集另建台账，不把原值说成图上结果")
    if not isinstance(values, list) or not 1 <= len(values) <= 12 or series and len(values) != 1:
        raise ValueError("请选择图表的数值字段，拆分系列时只能选一个数值字段")
    keys = [label, *([series] if series else []), *values]
    if any(not isinstance(f, str) or not _FIELD.fullmatch(f) for f in [rows, *keys]) or len(set(keys)) != len(keys):
        raise ValueError("请选择图表的明确数据行、标签和数值字段，字段不能重复或使用嵌套路径")
    unit = options.get("unit", block.get("unit")) or ""
    if not isinstance(unit, str) or len(unit) > 20 or (unit and not unit.isprintable()):
        raise ValueError("图表度量单位须为 20 字以内普通文字")
    columns = [{"key": key, "label": f"{key}（{unit}）" if unit and key in values else key} for key in keys]
    return {"type": "table", "metric": block["metric"], "ledger_sheet": name, "rows": rows,
            "columns": columns, "limit_unbounded": True, "strict_row_source": True}


def verify_chart_sheet(data: dict, spec: dict) -> None:
    """Reject incompatible changes; do not stringify objects or pick a fallback rowset."""
    rows = data.get(spec["rows"])
    if not isinstance(rows, list):
        raise ValueError(f"工作表「{spec['ledger_sheet']}」没有图表所选的明确数据行「{spec['rows']}」")
    fields = [column["key"] for column in spec["columns"]]
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"工作表「{spec['ledger_sheet']}」第 {index} 行不是扁平数据")
        for field in fields:
            cell = row.get(field)
            if cell is not None and (type(cell) not in (str, bool, int, float)
                                     or type(cell) is float and not math.isfinite(cell)):
                raise ValueError(f"工作表「{spec['ledger_sheet']}」第 {index} 行的「{field}」不是可写入的标量")
