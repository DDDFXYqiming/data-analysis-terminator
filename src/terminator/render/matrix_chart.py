"""Consistent heatmap axes and missing-value policy; mirrored by web/src/chartMatrix.ts."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from unicodedata import east_asian_width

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


# A Word panel is drawn at its final size (not a large plot shrunken to fit).
# Reserve enough room for an 8pt scale, labels and table-cell values.
WORD_MODES = {"fit", "auto", "manual"}
WORD_MAX_PANELS = 24


@dataclass(frozen=True)
class WordMatrix:
    panels: list[tuple[int, int, int, int]]
    note: str = ""
    width: float | None = None
    row_cm: float = .60
    overhead: float = 3.4
    row_label_chars: int = 16
    col_label_chars: int = 12

    def image(self, panel):
        if self.width is None:
            return None
        return (self.width, self.overhead + self.row_cm * (panel[1] - panel[0]),
                self.row_label_chars, self.col_label_chars)


def wrapped(label, capacity, max_lines=4):
    lines, part, used = [], "", 0
    for char in label:
        width = 2 if east_asian_width(char) in "FWA" else 1
        if part and used + width > capacity:
            lines.append(part)
            if len(lines) == max_lines:
                lines[-1] = lines[-1][:-1] + "…"
                return lines, True
            part, used = "", 0
        part += char
        used += width
    return [*lines, part], False


def _cap(value, default, maximum):
    n = number(value)
    return int(n) if n is not None and int(n) == n and 1 <= n <= maximum else default


def word_plan(matrix: Matrix, options: dict, width_cm: float, height_cm: float) -> WordMatrix:
    mode = options.get("word_matrix_mode")
    if not matrix.rows or not matrix.cols:
        return WordMatrix([])
    if not isinstance(mode, str) or mode not in WORD_MODES:
        return WordMatrix(word_panels(matrix, width_cm))
    if width_cm < 7.5 or height_cm < 6:
        return WordMatrix([], "Word 可用纸面不足以保证矩阵字号；请增大可用宽高或缩小范围。")
    width = min(width_cm, 27.0)
    row_chars = max(12, min(30, int(width * 1.3)))
    col_chars = max(8, min(17, int(width * .8)))
    wrapped_rows = [wrapped(x, row_chars) for x in matrix.rows]
    wrapped_cols = [wrapped(x, col_chars) for x in matrix.cols]
    row_lines = max(len(lines) for lines, _ in wrapped_rows)
    col_lines = max(len(lines) for lines, _ in wrapped_cols)
    row_cm = .61 + .31 * (row_lines - 1)
    overhead = 3.05 + .30 * (col_lines - 1)
    # Limit density while leaving a separate row-label and colorbar gutter.
    gutter = 3.2 + min(2.6, row_chars / 12)
    cols = int((width - gutter) / (1.3 + .22 * (col_lines - 1)))
    rows = int((height_cm - overhead) / row_cm)
    if min(rows, cols) <= 0:
        return WordMatrix([], "Word 可用纸面不足以保证矩阵字号；请增大可用宽高或缩小范围。")
    note = ""
    if mode == "fit" and (rows < len(matrix.rows) or cols < len(matrix.cols)):
        note = "单幅无法保持可读字号，已按纸面自动拆分。"
    if mode == "manual":
        wanted_rows = _cap(options.get("word_matrix_rows"), 16, 60)
        wanted_cols = _cap(options.get("word_matrix_cols"), 8, 24)
        if min(wanted_rows, len(matrix.rows)) > rows or min(wanted_cols, len(matrix.cols)) > cols:
            note = "指定分面过密，已按可读上限拆分。"
        rows, cols = min(rows, wanted_rows), min(cols, wanted_cols)
    count = ((len(matrix.rows) + rows - 1) // rows
             * ((len(matrix.cols) + cols - 1) // cols))
    if count > WORD_MAX_PANELS:
        return WordMatrix([], f"需要 {count} 幅图，超过 Word 可读交付上限 {WORD_MAX_PANELS}；请缩小选取范围。")
    panels = [(r, min(r + rows, len(matrix.rows)), c, min(c + cols, len(matrix.cols)))
              for r in range(0, len(matrix.rows), rows) for c in range(0, len(matrix.cols), cols)]
    if any(limited for _, limited in (*wrapped_rows, *wrapped_cols)):
        note += " 极长标签在 Word 中显示缩写；HTML 保留完整标签。"
    return WordMatrix(panels, note.strip(), width, row_cm, overhead, row_chars, col_chars)


def word_block_plan(matrix, block, paper, *, lead="", note=""):
    from terminator.render.word_pagination import chart_text_height

    reserved = chart_text_height(paper, str(block.get("title") or ""), lead, note,
                                 "续图 88/88 · 行 888–888 · 列 888–888") + 1.2
    # The sink may release unusually long prose rather than shrink the figure.
    reserved = min(reserved, max(2.7, paper.height * .30))
    return word_plan(matrix, block.get("chart_options") or {}, paper.width, paper.height - reserved)
