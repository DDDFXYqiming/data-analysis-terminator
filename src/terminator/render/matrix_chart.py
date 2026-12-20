"""Consistent heatmap axes and missing-value policy; mirrored by web/src/chartMatrix.ts."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from terminator.render.kpi_card import _name as name, _number as number
from terminator.render.long_series import _natural
from terminator.render.share_charts import chart_data, partial_rows
from terminator.render.table_rows import table_cell as cell


@dataclass(frozen=True)
class Matrix:
    rows: list[str]
    cols: list[str]
    values: list[list[float | None]]
    bounds: tuple[float, float]
    row_label: str
    col_label: str
    unit: str
    note: str


def view(data, cfg) -> Matrix:
    rows, options, _limit = chart_data(data, cfg)
    row_key, col_key = (str(cfg.get(key) or "") for key in ("row_key", "col_key"))
    unit = str(options.get("unit") or cfg.get("unit") or "")
    value_key = cfg.get("value", "count")
    if isinstance(value_key, list):
        value_key = value_key[0] if len(value_key) == 1 else ""
    empty = Matrix([], [], [], (0, 1), row_key, col_key, unit, "请选择两个不同维度和一个数值字段")
    if not row_key or not col_key or row_key == col_key or not value_key:
        return empty
    flipped = options.get("transpose") is True or options.get("transpose") in ("1", "true")
    if flipped:
        row_label, col_label = col_key, row_key
    else:
        row_label, col_label = row_key, col_key
    cells: dict[str, dict[str, float | None]] = {}
    columns = set()
    partial = partial_rows(data, len(rows))
    for row in rows:
        outer = name(cell(row, row_key))
        inner = cell(row, col_key)
        if isinstance(inner, dict) and isinstance(inner.get("buckets"), list):
            partial = partial or partial_rows(inner, len(inner["buckets"]))
            inner = inner["buckets"]
        pairs = [(item.get("key"), item.get("count")) for item in inner if isinstance(item, dict)] if isinstance(inner, list) else [
            (inner, cell(row, str(value_key)))]
        for key, raw in pairs:
            label = name(key)
            if not outer or not label:
                continue
            r, c = (label, outer) if flipped else (outer, label)
            columns.add(c)
            bucket = cells.setdefault(r, {})
            val = number(raw)
            if val is not None and c in bucket:
                val = bucket[c] + val if bucket[c] is not None else None
            bucket[c] = val if val is None or isfinite(val) else None

    order = sorted(cells, key=_natural)
    cols = sorted(columns, key=_natural)
    top = max(0, int(number(options.get("matrix_top_n")) or 0))
    if top:
        def by_total(key):
            vals = [x for x in cells[key].values() if x is not None]
            total = sum(vals)
            return not vals or not isfinite(total), -total if isfinite(total) else 0, _natural(key)
        order = sorted(order, key=by_total)[:top]
    if not order or not cols:
        return empty
    if len(order) * len(cols) > 15000:
        return Matrix([], [], [], (0, 1), row_label, col_label, unit, "矩阵范围太大，请先缩小数据范围或设置行数上限")
    normalize = options.get("matrix_scale") == "row_percent"
    matrix = []
    missing, zero_base = 0, 0
    for key in order:
        values = [cells[key].get(col) for col in cols]
        if normalize:
            if partial or any(v is None or v < 0 for v in values):
                missing += 1
                values = [None] * len(cols)
            else:
                total = sum(values)
                if not total or not isfinite(total):
                    zero_base += 1
                    values = [None] * len(cols)
                else:
                    values = [n / total * 100 for n in values]
        matrix.append(values)
    nums = [n for row in matrix for n in row if n is not None]
    low, high = min([0, *nums]), max([0, *nums])
    bounds = (0, 100) if normalize else (low, high if high > low else low + 1)
    note = ["按每行完整数据归一" if normalize else "原始值；空白不等于 0"]
    if top:
        note.append(f"按全期返回值选前 {len(order)} 行，各列使用同一集合")
    if partial:
        note.append("来源不完整，不能当作全量")
    if missing:
        note.append(f"{missing} 行分母未知或不适用")
    if zero_base:
        note.append(f"{zero_base} 行无正分母")
    return Matrix(order, cols, matrix, bounds, row_label, col_label, "%" if normalize else unit, "；".join(note))


def word_panels(matrix: Matrix, width_cm: float):
    nc = max(3, min(11, int((width_cm - 2.8) / 1.4)))
    nr = 16
    return [(r, min(r + nr, len(matrix.rows)), c, min(c + nc, len(matrix.cols)))
            for r in range(0, len(matrix.rows), nr) for c in range(0, len(matrix.cols), nc)]
