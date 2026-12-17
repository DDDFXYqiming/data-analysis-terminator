from __future__ import annotations

import json
import re
from html import escape

from typing import Any

from terminator.render.renderers_core import _escape_table, _find_metric_result
from terminator.render.table_cell_marks import cell_mark, mark_legend, mark_rule
from terminator.render.table_data_bars import bar_cell, bar_range
from terminator.render.table_merge import merge_spans
from terminator.render.table_views import present
from terminator.render.table_rows import filter_rows, table_cell
from terminator.render.table_rows import path_value as _value
from terminator.render.table_sparklines import (
    sort_sparks, spark_ends, spark_extent, spark_points, spark_rule, spark_values,
)


class TableNumbering:

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        config = config if isinstance(config, dict) else {}
        self.enabled = bool(config.get("enabled"))
        self.table_prefix = str(config.get("table_prefix") or "表")
        self.figure_prefix = str(config.get("figure_prefix") or "图")
        self.by_chapter = bool(config.get("by_chapter", True))
        self.chapter = 0
        self.collect_only = False
        self.registry: dict[tuple, str] = {}
        self._table_index = 0
        self._figure_index = 0

    def begin_chapter(self, number: Any) -> None:
        """换章：重置章号并清零章内计数。跨章不串号靠的就是这里。"""
        try:
            self.chapter = int(number or 0)
        except (TypeError, ValueError):
            self.chapter = 0
        self.rewind()

    def rewind(self) -> None:
        self._table_index = 0
        self._figure_index = 0

    def label(self, kind: str, title: Any = "") -> str:
        """生成一个编号并登记，返回可显示的全称（如「表 3-2」）。"""
        if kind == "figure":
            self._figure_index += 1
            index = self._figure_index
            prefix = self.figure_prefix
        else:
            self._table_index += 1
            index = self._table_index
            prefix = self.table_prefix
        number = f"{self.chapter or 1}-{index}" if self.by_chapter else str(index)
        label = f"{prefix} {number}"
        if title:
            key = (self.chapter, kind, str(title))
            # 同名标题只认第一个 —— 后面出现同名的表不该覆盖前面的编号，
            # 否则正文里「见表 X」会指到最后一个同名的东西上
            self.registry.setdefault(key, label)
        return label

    def reference(self, kind: str, title: str) -> str:
        """按标题反查编号。查不到返回空串，调用方保持原占位符。"""
        return self.registry.get((self.chapter, kind, str(title or "")), "")


def _number_only(label: str) -> str:
    return label.split(" ", 1)[1] if " " in label else label


# `{table_ref: 标题}` / `{figure_no: 标题}`；允许双花括号（模板转义写法）
_REF_RE = re.compile(
    r"\{\{(table|figure)_(ref|no)\s*:\s*([^{}]+?)\s*\}\}|\{(table|figure)_(ref|no)\s*:\s*([^{}]+?)\s*\}"
)


def _apply_refs(text: str, numbering: TableNumbering | None) -> str:
    """把正文里的编号引用替换成真实编号。

    `_ref` 出全称（「表 3-2」），`_no` 只出号（「3-2」）——
    有些句子写「见 3-2」不重复「表」字。

    **查不到就原样留着**，不输出空串：空串会让句子读起来少一截，
    而原样留着至少能一眼看出「这里配错了」。
    """
    if numbering is None or not numbering.enabled or numbering.collect_only:
        return text
    if "{" not in str(text):
        return text

    def repl(match: re.Match) -> str:
        kind = "figure" if (match.group(1) or match.group(4)) == "figure" else "table"
        mode = match.group(2) or match.group(5)
        title = match.group(3) or match.group(6)
        label = numbering.reference(kind, title)
        if not label:
            return match.group(0)
        return _number_only(label) if mode == "no" else label

    return _REF_RE.sub(repl, str(text))


# 会产出表格的块类型。列注只对这些有意义 —— 给 summary/text/chart 块
# 加「列名=说明」是在解释一个不存在的表格。
#
# `chart` 不在里面：图表的「列」是图例/轴，不是表格列，列注用不上。
_NOTE_KINDS = frozenset({"table", "ranked", "stats", "pairs", "pairs_long",
                         "matrix", "filters", "fields", "catalog", "count"})


def table_labels(lines: list[str]) -> list[str]:
    for index, line in enumerate(lines):
        if not line.startswith("|"):
            continue
        separator = lines[index + 1] if index + 1 < len(lines) else ""
        if separator.startswith("|") and set(
            separator.replace("|", "").replace(" ", "")
        ) <= set("-:"):
            return [cell.strip() for cell in line.strip().strip("|").split("|") if cell.strip()]
    return []


def column_note(
    block: dict[str, Any], notes: dict[str, Any], labels: list[str] | None = None
) -> str:
    parts: list[str] = []
    covered: set[str] = set()

    def add(label: str, text: str) -> None:
        label = str(label or "").strip()
        text = str(text or "").strip()
        if not label or not text or label in covered:
            return
        # 去掉句尾标点，最后由统一的 `；` + `。` 收口
        parts.append(f"{label}={text.rstrip('。；;.')}")
        covered.add(label)

    for column in block.get("columns") or []:
        if not isinstance(column, dict):
            continue
        key = str(column.get("key") or "")
        label = str(column.get("label") or key)
        add(label, column.get("note") or notes.get(key) or notes.get(label) or "")

    block_labels = block.get("labels")
    if isinstance(block_labels, dict):
        for value in block_labels.values():
            name = str(value or "").strip()
            add(name, notes.get(name) or "")

    for label in labels or []:
        add(label, notes.get(str(label).strip()) or "")

    if not parts:
        return ""
    return "；".join(parts) + "。"


def _display_text(value: Any, limit: int = 160) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text[:limit]


def _meta_value(data: Any, keys: tuple[str, ...]) -> str:
    if not isinstance(data, dict):
        return ""
    for key in keys:
        text = _display_text(data.get(key))
        if text:
            return text
    payload = data.get("payload")
    if isinstance(payload, dict):
        for key in keys:
            text = _display_text(payload.get(key))
            if text:
                return text
    return ""


def _range_bound(value: Any) -> str:
    if not isinstance(value, dict):
        return _display_text(value, 80)
    for key in ("value_as_string", "key_as_string", "value", "key"):
        text = _display_text(value.get(key), 80)
        if text:
            return text
    return ""


def table_metadata_period(data: Any) -> str:
    explicit = _meta_value(data, ("period", "report_period", "month"))
    if explicit:
        return explicit
    if not isinstance(data, dict):
        return ""
    for source in (data, data.get("payload")):
        if not isinstance(source, dict):
            continue
        start = _range_bound(source.get("period_min"))
        end = _range_bound(source.get("period_max"))
        if start and end:
            return start if start == end else f"{start} 至 {end}"
        if start or end:
            return start or end
    return ""


def table_context_note(block: dict[str, Any], data: Any) -> str:
    source = _display_text(block.get("source_note")) or _meta_value(data, ("source_title", "source_name", "source_label"))
    period = _display_text(block.get("period_note")) or table_metadata_period(data)
    filtering = _display_text(block.get("filter_note")) or _meta_value(data, ("filter_summary", "filter_label"))
    parts = []
    if source:
        parts.append(f"来源：{source}")
    if period:
        parts.append(f"统计期：{period}")
    if filtering:
        parts.append(f"筛选口径：{filtering}")
    return " · ".join(parts)


def render_block_title(
    block: dict[str, Any],
    data: dict[str, Any],
    numbered: bool = True,
) -> list[str]:
    title = str(block.get("title") or "")
    if not title:
        return []
    text = _render_text(title, data)
    numbering = block.get("_numbering")
    if numbered and isinstance(numbering, TableNumbering) and numbering.enabled:
        # 图表块用 figure，其余都算表。这里只判 `kind` 字段，
        # 因为 `_ranked`/`_ratio` 这些也是表格，只是渲染形状不同。
        kind = "figure" if str(block.get("kind") or "") == "figure" else "table"
        return [f"**{numbering.label(kind, title)} {text}**", ""]
    return [f"**{text}**", ""]


def _template_value(data: dict, match: Any) -> str:
    value = _value(data, match.group(1))
    if value is None or value == "":
        return match.group(0)
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return _format(value, "int")
    if isinstance(value, float):
        return _format(value, "float")
    # 列表直接 `str()` 会印成 `['高新分馆', '北湖分馆']` —— 那是 Python 的 repr，
    # 不是中文报告里的句子。按中文顿号连接；元素是数字时照样走格式化。
    if isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            if isinstance(item, bool):
                parts.append("是" if item else "否")
            elif isinstance(item, int):
                parts.append(_format(item, "int"))
            elif isinstance(item, float):
                parts.append(_format(item, "float"))
            elif item is None or item == "":
                parts.append("—")
            else:
                parts.append(str(item))
        return "、".join(parts)
    if isinstance(value, dict):
        return "、".join("%s %s" % (k, v) for k, v in value.items())
    return str(value)


def _format(value: Any, kind: str) -> str:
    if value is None or value == "":
        return "—"
    try:
        if kind == "int":
            return "{:,}".format(int(round(float(value))))
        if kind == "float":
            return "{:,.2f}".format(float(value))
        if kind == "percent":
            return "%.2f%%" % float(value)
        if kind == "percent1":
            return "%.1f%%" % float(value)
        if kind == "hours":
            return "{:,.1f}".format(float(value))
    except (TypeError, ValueError, OverflowError):
        return _escape_table(value)
    return _escape_table(value)


_PCT_KINDS = frozenset({"pct", "percent", "pct2", "percent2"})
_PCT1_KINDS = frozenset({"pct1", "percent1"})
_SIGN_KINDS = frozenset({"signpct", "signpct2"})
_WAN_KINDS = frozenset({"wan", "w"})


def format_scalar(value: float, kind: str) -> str:
    number = float(value)
    if kind in _WAN_KINDS:
        # 中文报告里「万」是个量级词，不是单位后缀：不足一万就写原数，
        # 写成「0.6万」这种反而要读者自己换算回去。
        if abs(number) >= 10000:
            return "%.1f万" % (number / 10000.0)
        return "{:,}".format(int(round(number)))
    if kind == "share":
        # `share` 是 0~1 的小数，`pct` 是已经乘过 100 的百分数 ——
        # 这两个混用会让 61% 印成 6100%，所以分开。
        return "%.2f%%" % (number * 100)
    if kind in _PCT_KINDS:
        return "%.2f%%" % number
    if kind in _PCT1_KINDS:
        return "%.1f%%" % number
    if kind in _SIGN_KINDS:
        return "%+.2f%%" % number
    if kind == "dirpct":
        # 「上升/下降」比一个正负号更贴中文句子的读法：
        # 「环比-12.34%」要读者自己翻译，「环比下降12.34%」不用。
        return ("上升%.2f%%" if number >= 0 else "下降%.2f%%") % abs(number)
    if kind == "pp":
        return "%+.2fPP" % number
    if kind == "score":
        return "%.2f" % number
    if kind == "hours":
        return "%.1f" % number
    if kind == "int":
        return "{:,}".format(int(round(number)))
    if kind == "float":
        return "{:,.2f}".format(number)
    return ""


def _table_fields(rows: list[dict]) -> list[str]:
    keys: dict[str, None] = {}

    def visit(key: str, value: Any) -> None:
        if not key.strip():
            return
        if isinstance(value, (dict, list)):
            parts = value.items() if isinstance(value, dict) else enumerate(value)
            for part, cell in parts:
                visit(f"{key}.{part}", cell)
        else:
            keys[key] = None

    for row in rows:
        for key, value in row.items():
            visit(str(key), value)
    return list(keys)


def _plain_mark(value: str, *, markdown: bool = False) -> str:
    value = value.replace("|", "｜")
    return re.sub(r"([\\`*_\[\]~])", r"\\\1", escape(value, quote=False)) if markdown else value


def _table(data: dict[str, Any], block: dict[str, Any], *, target: str = "markdown") -> list[str]:
    html_bars = target == "html"
    key = block.get("rows")
    if key is None:
        def row_array(value: Any) -> bool:
            return isinstance(value, list) and (any(isinstance(r, dict) for r in value) or all(r is None for r in value))

        key = next((k for k in ("items", "rows") if isinstance(data.get(k), dict) or row_array(data.get(k))), None)
        if key is None:
            key = next((k for k, v in data.items() if row_array(v)), "items")
    source = _value(data, str(key)) if "." in str(key) else data.get(str(key))
    if source is None:
        source = data.get(str(key))
    # 显式指定来源的条件表不能在缺失时从别的数组中筛出貌似正确的行。
    if source is None and not ("row_filter" in block and block.get("rows") is not None):
        for fallback in ("rows", "items", "points"):
            if isinstance(data.get(fallback), (list, dict)):
                source = data.get(fallback)
                break
    if isinstance(source, dict):
        rows = [{"key": k, "count": v} for k, v in source.items()]
    else:
        rows = [r for r in source if isinstance(r, dict)] if isinstance(source, list) else []
    original = rows
    if "row_filter" in block:
        rows = filter_rows(rows, block["row_filter"])
    keep_next = []
    view = present(data, block, original, rows, keep_next)
    raw = block.get("columns", [])
    if view is not None:
        columns, rows = view
    elif data.get("pivotSeries"):
        labels = (data.get("pivotLabels") or {}).get(key, {})
        columns = [c for c in raw if isinstance(c, dict) and isinstance(c.get("key"), str) and c["key"].strip()] if isinstance(raw, list) else []
        used_keys = {c["key"] for c in columns}
        known = (block.get("pivot_known_columns") or {}).get(key, [])
        if columns and isinstance(known, list):
            used_keys.update(k for k in known if isinstance(k, str))
        columns.extend({"key": k, "label": labels.get(k, k)} for k in _table_fields(rows) if k not in used_keys)
    elif isinstance(raw, list) and not raw:
        labels = data.get("labels", {}) if data.get("calendarSeries") or data.get("rankSeries") or data.get("scopeSeries") else {}
        columns = [{"key": k, "label": labels.get(k, k)} for k in _table_fields(rows)]
    else:
        columns = [c for c in raw if isinstance(c, dict) and isinstance(c.get("key"), str)
                   and c["key"].strip()] if isinstance(raw, list) else []
    if not view and not data.get("pivotSeries") and any(c.get("header_hidden") for c in columns):
        columns = [c for c in columns if not c.get("header_hidden")]
        if not columns:
            raise ValueError("表格至少需要一列可见列")
    groups = [str(c.get("header_group") or "").strip() for c in columns]
    trends = [spark_rule(column) for column in columns]
    ranking = next((rule for rule in trends if rule and rule.get("order") == "latest_desc"), None)
    ordered = sort_sparks(rows, ranking)
    if view is not None:
        rows = ordered
    elif data.get("pivotSeries"):
        limit = int(block.get("limit", 2000))
        rows = [r for r in ordered if r.get("pivot_kind") != "汇总"][:limit] + [r for r in ordered if r.get("pivot_kind") == "汇总"]
    else:
        rows = ordered[: int(block.get("limit", 200))]
    has_trends = any(trends)
    sequences = [[spark_values(row, rule) for row in rows] if rule else [] for rule in trends]
    scales = [spark_extent(series) if rule and rule["scale"] == "column" else None
              for rule, series in zip(trends, sequences)]
    ranges = [
        bar_range(c["data_bar"], [table_cell(row, c["key"]) for row in rows])
        if c.get("data_bar") and c.get("threshold") is None else None
        for c in columns
    ]
    rules = [mark_rule(c.get("cell_mark")) if c.get("threshold") is None else None for c in columns]
    has_marks = any(rule is not None for rule in rules)
    marked_cells = [
        [cell_mark(table_cell(row, c["key"]), rule) for c, rule in zip(columns, rules)]
        for row in rows
    ] if has_marks else []
    has_bars = any(bounds is not None for bounds in ranges)
    if has_bars:
        cells_with_bars = [
            [bar_cell(table_cell(row, c["key"]), bounds) for c, bounds in zip(columns, ranges)]
            for row in rows
        ]
    else:
        cells_with_bars = []
    placeholders = (data.get("_column_placeholders") or {}).get(str(key), {})
    # #324：勾选「合并相邻同值」的列按从左到右作为分组层级，在最终展示行序上算连续区段。
    merge_indexes = [i for i, (c, trend) in enumerate(zip(columns, trends)) if c.get("merge") and not trend]
    spans_by_key = merge_spans(rows, [columns[i]["key"] for i in merge_indexes], get_cell=table_cell) if merge_indexes else {}
    merges_payload: list[list[list[int]]] = []
    for i, column in enumerate(columns):
        if i not in merge_indexes:
            merges_payload.append([])
            continue
        spans = spans_by_key.get(column["key"]) or {}
        merges_payload.append([[r, s] for r, s in sorted(spans.items())])
    has_merges = any(merges_payload)
    lock_widths: list[float | None] = []
    has_locks = False
    for column in columns:
        lock = column.get("width")
        if isinstance(lock, (int, float)) and not isinstance(lock, bool) and float(lock) > 0:
            lock_widths.append(round(float(lock), 2))
            has_locks = True
        else:
            lock_widths.append(None)
    lines: list[str] = []
    lines.extend(render_block_title(block, data))
    if not rows or not columns:
        lines.extend([str(block.get("empty_text", "暂无数据。")), ""])
        return lines
    # #324：合并区段与列宽锁定随「表格展示」指令下发给 HTML 与 Word；
    # 纯文本（markdown）目标不下发，重复显示原值，导出仍是原有明细行数。
    show_visual = html_bars and (has_bars or has_marks or has_trends)
    emit_styles = show_visual or (target in ("html", "docx") and (has_merges or has_locks or any(groups)))
    if emit_styles or (target == "docx" and keep_next):
        styles: dict[str, Any] = {}
        if show_visual:
            if has_bars:
                styles["bars"] = [[cell[0] if cell else None for cell in row] for row in cells_with_bars]
            if has_marks:
                styles["marks"] = [[list(cell[:2]) if cell else None for cell in row] for row in marked_cells]
            if has_trends:
                styles["sparks"] = [
                    [
                        spark_points(sequences[i][r], scales[i] if trend["scale"] == "column" else spark_extent([sequences[i][r]]))
                        if trend else None for i, trend in enumerate(trends)
                    ]
                    for r in range(len(rows))
                ]
        if keep_next:
            styles["keep_next"] = keep_next
        if any(groups):
            styles["groups"] = groups
            if isinstance(block.get("repeat_headers"), bool):
                styles["repeat_headers"] = block["repeat_headers"]
        if has_merges:
            styles["merges"] = merges_payload
        if has_locks:
            styles["widths"] = lock_widths
        lines.append("[表格展示] " + json.dumps(styles, separators=(",", ":")))
    titles = [c["key"] if c.get("label") is None else c["label"] for c in columns]
    if target == "markdown":
        titles = [f"{g} / {t}" if g else t for g, t in zip(groups, titles)]
    lines.append("| " + " | ".join(_escape_table(t) for t in titles) + " |")
    lines.append("| " + " | ".join("---:" if column.get("format") not in (None, "text") else "---" for column in columns) + " |")
    for row_index, row in enumerate(rows):
        cells = []
        for column_index, column in enumerate(columns):
            trend = trends[column_index]
            if trend:
                seq = sequences[column_index][row_index]
                ends = spark_ends(seq)
                if ends is None:
                    cells.append("无趋势数据")
                else:
                    first, last = ends
                    fields = trend["fields"]
                    fmt = str(column.get("format", "text"))
                    latest = _format(table_cell(row, fields[last]), fmt)
                    if html_bars:
                        cells.append(latest)
                    else:
                        start = _format(table_cell(row, fields[first]), fmt)
                        first_name = _plain_mark(fields[first], markdown=target == "markdown")
                        last_name = _plain_mark(fields[last], markdown=target == "markdown")
                        cells.append(f"首值 {start}（{first_name}）；末值 {latest}（{last_name}）")
                continue
            bar = cells_with_bars[row_index][column_index] if has_bars else None
            key = column["key"]
            value = table_cell(row, key)
            if key in placeholders and value in (None, ""):
                value = placeholders[key]
            elif column.get("threshold") is not None:
                try:
                    hit = float(value) < float(column["threshold"])
                except (TypeError, ValueError, OverflowError):
                    hit = False
                value = (
                    str(column.get("threshold_text", "低于阈值"))
                    if hit
                    else column.get("threshold_ok_text")
                )
            elif not bar and column.get("truncate") and value is not None:
                text = str(value).replace("|", "｜")
                try:
                    limit = int(column["truncate"])
                except (TypeError, ValueError, OverflowError):
                    limit = len(text)
                if len(text) > limit:
                    value = text[: max(limit - 1, 1)].rstrip("，。、；：,.;:") + "…"
                else:
                    value = text
            label = _format(value, str(column.get("format", "text")))
            mark = marked_cells[row_index][column_index] if has_marks else None
            if mark and mark[2] and not label.startswith("+"):
                label = "+" + label
            if bar and bar[1]:
                label += f"（{bar[1]}）"
            if mark and not html_bars:
                label += f"（{_plain_mark(mark[0], markdown=target == 'markdown')}）"
            cells.append(label)
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    if has_trends:
        for column, trend in zip(columns, trends):
            if not trend:
                continue
            name = _plain_mark(str(column.get("label") or column["key"]), markdown=target == "markdown")
            mode = "展示行共用刻度，可对比绝对高低" if trend["scale"] == "column" else "逐行刻度，只比较各行自身走势"
            lines.extend([f"{name}趋势：{mode}；缺值为断点。", ""])
    if has_marks:
        for column, rule in zip(columns, rules):
            if rule:
                title = _escape_table(column["label"] if column.get("label") is not None else column["key"])
                note = _plain_mark(mark_legend(rule), markdown=target == "markdown")
                lines.extend([f"{title}标记：{note}", ""])
    if has_bars:
        if not html_bars:
            lines.extend(["数据条：本格式保留原数与正负方向，不绘制色条。", ""])
        if any(bounds is not None and c["data_bar"]["mode"] == "auto" for c, bounds in zip(columns, ranges)):
            lines.extend(["数据条自动范围按本表当前显示的数值行计算（含显示的小计）。", ""])
    return lines


def _ranked(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    key = str(block.get("rows", ""))
    rows = data.get(key) if key else None
    if rows is None:
        rows = data.get("items") or data.get("points") or []
    lines: list[str] = []
    # 标题（含编号）先输出，再判空。
    #
    # 反过来会让空表连编号一起吞掉：不只是「这张表没号」，而是计数器少走
    # 一格，后面所有表**整体往前错位**。用户看到「表 3-5」后面直接跳「表 3-7」
    # 会以为是排版坏了，实际是这里提前 return。
    lines.extend(render_block_title(block, data))
    if not rows:
        lines.extend([str(block.get("empty_text", "暂无数据。")), ""])
        return lines
    total = sum(int(row.get("count") or 0) for row in rows) or 1
    name_label = str(block.get("name_label") or "名称")
    count_label = _escape_table(str(block.get("count_label") or "数量"))
    show_rank = bool(block.get("show_rank", True))
    if show_rank:
        lines.append("| 排名 | %s | %s | 占比 |" % (name_label, count_label))
        lines.append("| ---: | --- | ---: | ---: |")
    else:
        lines.append("| %s | %s | 占比 |" % (name_label, count_label))
        lines.append("| --- | ---: | ---: |")
    key_labels = block.get("key_labels") or {}
    for index, row in enumerate(list(rows)[: int(block.get("limit", 15))], 1):
        count = int(row.get("count") or 0)
        cells = ["%d" % index] if show_rank else []
        name = row.get("key")
        name = "" if name is None else str(name)
        cells.extend([_escape_table(key_labels.get(name, name)), "{:,}".format(count), "%.2f%%" % (count / total * 100)])
        lines.append("| %s |" % " | ".join(cells))
    lines.append("")
    return lines


def _ratio(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    total = data.get("doc_count", data.get("total", data.get("value")))
    lines = ["| 指标 | 数量 |", "| --- | ---: |"]
    lines.append("| %s | %s |" % (_escape_table(block.get("label", "计数")), "{:,}".format(int(total or 0))))
    lines.append("")
    return lines


def _stats(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    stats = data.get("stats") or {}
    percentiles = data.get("percentiles") or {}
    labels = block.get("labels") or {}
    lines: list[str] = []
    lines.extend(render_block_title(block, data))
    lines.extend(["| 指标 | 数值 |", "| --- | ---: |"])
    for label, key in ((block.get("count_label", "数量"), "count"), ("平均值", "avg"), ("中位数(P50)", "50.0"), ("P95", "95.0"), ("最大值", "max")):
        if key in stats or key in percentiles:
            value = stats.get(key, percentiles.get(key))
            lines.append("| %s | %s |" % (labels.get(key, label), _format(value, "hours" if key != "count" else "int")))
    lines.append("")
    return lines


def _pairs(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    buckets = data.get("buckets") or []
    sub_name = str(block.get("sub_name", "by_value"))
    columns = block.get("columns", [])
    lines: list[str] = []
    lines.extend(render_block_title(block, data))
    lines.append("| " + " | ".join(str(column.get("label", "")) for column in columns) + " |")
    lines.append("| " + " | ".join("---:" if column.get("format") not in (None, "text") else "---" for column in columns) + " |")
    for bucket in list(buckets)[: int(block.get("limit", 40))]:
        row: dict[str, Any] = {"key": bucket.get("key", ""), "count": bucket.get("doc_count", 0)}
        for sub in bucket.get(sub_name, {}).get("buckets", []):
            row["%s_%s" % (sub_name, sub.get("key"))] = sub.get("doc_count", 0)
        for column in columns:
            key = str(column.get("key", ""))
            if key.startswith(sub_name + "_") and key not in row:
                row[key] = 0
        lines.append("| " + " | ".join(_format(row.get(str(column.get("key", ""))), str(column.get("format", "text"))) for column in columns) + " |")
    lines.append("")
    return lines


def _pairs_long(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    buckets = data.get("buckets") or []
    sub_name = str(block.get("sub_name", "by_value"))
    outer_limit = int(block.get("outer_limit", 0) or 0)
    if outer_limit:
        buckets = list(buckets)[:outer_limit]
    inner_limit = int(block.get("inner_limit", 0) or 0)
    lines: list[str] = []
    lines.extend(render_block_title(block, data))
    lines.append("| %s | %s | %s | %s |" % (
        block.get("outer_label", "名称"), block.get("sub_label", "子项"), block.get("count_label", "数量"), block.get("share_label", "组内占比"),
    ))
    lines.append("| --- | --- | ---: | ---: |")
    limit = int(block.get("limit", 60))
    emitted = 0
    for bucket in buckets:
        total = int(bucket.get("doc_count") or 0) or 1
        subs = list(bucket.get(sub_name, {}).get("buckets", []))
        if inner_limit:
            subs = subs[:inner_limit]
        for sub in subs:
            count = int(sub.get("doc_count") or 0)
            lines.append("| %s | %s | %s | %.2f%% |" % (
                _escape_table(bucket.get("key", "")), _escape_table(sub.get("key", "")),
                "{:,}".format(count), count / total * 100,
            ))
            emitted += 1
            if emitted >= limit:
                break
        if emitted >= limit:
            break
    lines.append("")
    return lines


def _filters(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    specs = block.get("rows_map") or []
    if not specs:
        return [str(block.get("empty_text", "暂无数据。")), ""]
    lines: list[str] = []
    lines.extend(render_block_title(block, data))
    lines.append("| " + " | ".join(str(column.get("label", "")) for column in block.get("columns", [])) + " |")
    lines.append("| " + " | ".join("---:" if column.get("format") else "---" for column in block.get("columns", [])) + " |")
    for spec in specs:
        count = (data.get(str(spec.get("name", ""))) or {}).get("doc_count", 0)
        cells = []
        for column in block.get("columns", []):
            key = str(column.get("key", ""))
            value = count if key == "count" else spec.get(key, "")
            cells.append(_format(value, str(column.get("format", "text"))))
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    return lines


_TEMPLATE_RE = re.compile(
    r"\{([a-zA-Z_][a-zA-Z0-9_.]*)(?::([a-z][a-z0-9_]*))?\}"
)


def _render_text(template: str, data: dict[str, Any]) -> str:
    def repl(match: re.Match) -> str:
        key = match.group(1)
        kind = match.group(2) or ""
        value = _value(data, key)
        if value is None:
            return "—"
        if isinstance(value, bool):
            return "是" if value else "否"
        if kind and isinstance(value, (int, float)):
            formatted = format_scalar(float(value), kind)
            if formatted:
                return formatted
        if isinstance(value, int):
            return "{:,}".format(value)
        if isinstance(value, float):
            text = ("%.2f" % value).rstrip("0").rstrip(".")
            if abs(value) >= 1000:
                whole, dot, frac = text.partition(".")
                text = "{:,}".format(int(whole)) + dot + frac
            return text
        # 列表/字典不是「没有值」，不该印成「—」—— 那是 Python repr 以外的另一种
        # 丢信息方式。按顿号摊平，和 `_template_value` 保持一致。
        if isinstance(value, (list, tuple)):
            return "、".join(str(item) for item in value) if value else "—"
        if isinstance(value, dict):
            return "、".join("%s %s" % (k, v) for k, v in value.items()) if value else "—"
        text = str(value)
        if re.fullmatch(r"\d{4}-\d{2}", text):
            return "%s年%d月" % (text[:4], int(text[5:7]))
        return text

    return _TEMPLATE_RE.sub(repl, str(template))


def _findings(report_data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    default_metric = str(block.get("metric", ""))
    rendered = []
    for item in block.get("items", []):
        metric_id = str(item.get("metric") or default_metric)
        data = _find_metric_result(report_data, metric_id)
        if data.get("_finding_notice") and not data.get("text"):
            data = {**data, "text": data["_finding_notice"]}
        if "text" in item:
            text = _render_text(str(item["text"] or ""), data).strip()
        else:
            text = str(data.get("text") or "").strip()
        if text:
            rendered.append(text)
    if not rendered:
        return []
    lines.extend(["**%s**" % block.get("title", "核心发现"), ""])
    if block.get("paragraph") is True:
        # Word 按 Markdown 行拆段；合并模板内部换行，保留各项原有标点。
        lines.append(" ".join(line.strip() for text in rendered for line in text.splitlines() if line.strip()))
    else:
        lines.extend("- %s" % text for text in rendered)
    lines.append("")
    return lines


def _catalog(block: dict[str, Any], report_data: dict[str, Any], data: dict[str, Any] | None = None) -> list[str]:
    header: list[str] = render_block_title(block, data or {})
    lines = header + [
        "| %s | %s | %s | %s |"
        % (
            block.get("name_label", "分析项"),
            block.get("formula_label", "计算口径"),
            block.get("value_label", "本期值"),
            block.get("note_label", "说明"),
        ),
        "| --- | --- | ---: | --- |",
    ]
    cache: dict[str, dict[str, Any]] = {}
    for item in block.get("items", []):
        metric_id = str(item.get("metric", ""))
        raw = None
        metric_data: dict[str, Any] = {}
        if metric_id:
            if metric_id not in cache:
                cache[metric_id] = _find_metric_result(report_data, metric_id)
            metric_data = cache[metric_id]
            raw = _value(metric_data, str(item.get("key", ""))) if item.get("key") else None
        if isinstance(raw, dict):
            raw = raw.get(item.get("pick", "count"))
        value = _format(raw, str(item.get("format", "text"))) if raw not in (None, "") else str(item.get("empty", "—"))
        lines.append(
            "| %s | %s | %s | %s |"
            % (
                _render_text(str(item.get("name", "")), metric_data),
                _render_text(str(item.get("formula", "")), metric_data),
                value,
                _render_text(str(item.get("note", "")), metric_data),
            )
        )
    lines.append("")
    return lines



def _enum(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    rows_key = str(block.get("rows") or "items")
    rows = _value(data, rows_key)
    if not isinstance(rows, list):
        rows = data.get(rows_key) or []
    template = str(block.get("template") or "{key}")
    prefixes = block.get("prefixes") or []
    limit = int(block.get("limit") or 0)
    parts: list[str] = []
    for index, row in enumerate(rows):
        if limit and index >= limit:
            break
        if not isinstance(row, dict):
            continue
        text = _render_text(template, row).strip()
        if not text or text == "—":
            continue
        prefix = str(prefixes[index]) if index < len(prefixes) else ""
        parts.append(prefix + text)
    if not parts:
        return [str(block.get("empty_text", "暂无数据。")), ""]
    separator = str(block.get("separator") or "；")
    lead = str(block.get("lead") or "")
    tail = str(block.get("tail") or "")
    return [lead + separator.join(parts) + tail, ""]


def _matrix(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    rows_key = str(block.get("rows", "items"))
    sub_name = str(block.get("sub_name", "by_category"))
    outer_label = str(block.get("outer_label", "月份"))
    items = list(data.get(rows_key) or [])
    if not items:
        return render_block_title(block, data) + [
            str(block.get("empty_text", "暂无数据。")),
            "",
        ]
    totals: dict[str, int] = {}
    for item in items:
        for sub in item.get(sub_name) or []:
            name = str(sub.get("key"))
            totals[name] = totals.get(name, 0) + int(sub.get("count") or 0)
    columns = sorted(totals, key=lambda name: -totals[name])
    limit = int(block.get("column_limit", 0))
    if limit:
        columns = columns[:limit]
    matrix: dict[str, dict[str, int]] = {}
    outer_totals: dict[str, int] = {}
    for item in items:
        key = str(item.get("key"))
        outer_totals[key] = int(item.get("count") or 0)
        for sub in item.get(sub_name) or []:
            matrix.setdefault(key, {})[str(sub.get("key"))] = int(sub.get("count") or 0)
    lines: list[str] = []
    lines.extend(render_block_title(block, data))
    header = "| %s | %s | %s |" % (outer_label, " | ".join(columns), block.get("total_label", "合计"))
    lines.append(header)
    lines.append("| --- | %s%s |" % ("---: | " * len(columns), "---:"))
    for key in [str(item.get("key")) for item in items]:
        cells = " | ".join(_format(matrix.get(key, {}).get(name, 0), "int") for name in columns)
        lines.append("| %s | %s | %s |" % (key, cells, _format(outer_totals.get(key, 0), "int")))
    column_totals = " | ".join(_format(totals[name], "int") for name in columns)
    lines.append("| %s | %s | %s |" % (block.get("total_label", "合计"), column_totals, _format(sum(outer_totals.values()), "int")))
    lines.append("")
    return lines

def _fields(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    lines = ["| %s | %s |" % (block.get("name_label", "指标"), block.get("value_label", "数值")), "| --- | ---: |"]
    for item in block.get("items", []):
        key = str(item.get("key", ""))
        raw = _value(data, key)
        if isinstance(raw, dict):
            raw = raw.get(item.get("pick", "count"))
        lines.append("| %s | %s |" % (item.get("label", key), _format(raw, str(item.get("format", "text")))))
    lines.append("")
    return lines


_DATA_BLOCKS = {
    "table": _table,
    "ranked": _ranked,
    "count": _ratio,
    "stats": _stats,
    "pairs": _pairs,
    "pairs_long": _pairs_long,
    "matrix": _matrix,
    "enum": _enum,
    "filters": _filters,
    "fields": _fields,
}
TABLE_BLOCK_TYPES = frozenset(_DATA_BLOCKS) | {"text", "summary", "template", "catalog", "findings", "chart", "row", "kpi"}


def _render_block_lines(
    block: dict[str, Any],
    report_data: dict,
    narratives: dict,
    profile_config: dict | None,
    numbering: Any,
    lines: list[str],
) -> None:
    block = {"count_label": (profile_config or {}).get("count_label", "数量"), **block}
    kind = str(block.get("type", "table"))
    if "row_filter" in block and (kind != "table" or block.get("nested")):
        raise ValueError("row_filter 仅支持普通 table 块")
    if block.get("ledger_only"):
        return
    block_start = len(lines)
    if numbering is not None:
        block = {**block, "_numbering": numbering}
    if kind == "text":
        body = str(block.get("text", ""))
        body_data = _find_metric_result(report_data, str(block.get("metric", "")))
        body = _apply_refs(_scope_text(body, report_data, body_data, profile_config), numbering)
        lines.extend([body, ""])
        return
    data = _find_metric_result(report_data, str(block.get("metric", "")))
    if block.get("lead") and kind != "enum":
        lines.extend([_scope_text(str(block["lead"]), report_data, data, profile_config), ""])
    if kind == "summary":
        text = str(data.get("text") or "").strip()
        lines.extend([text or str(block.get("empty_text", "")), ""])
        if block.get("tail"):
            lines.extend([_scope_text(str(block["tail"]), report_data, data, profile_config), ""])
        return
    if kind == "template":
        text = str(block.get("text", ""))
        for key, value in data.items():
            if isinstance(value, (str, int, float)):
                text = text.replace("{%s}" % key, _format(value, "int" if isinstance(value, int) else "text"))
        text = re.sub(r"\{([A-Za-z_][A-Za-z0-9_.]*)\}", lambda m: _template_value(data, m), text)
        lines.extend([text.strip(), ""])
        return
    if kind == "table":
        if (data.get("calendarSeries") or data.get("rankSeries") or data.get("pivotSeries") or data.get("scopeSeries")) and data.get("scope"):
            lines.extend([_plain_mark(str(data["scope"]), markdown=True), ""])
        if data.get("groupCoverage"):
            from terminator.render.aggregate_coverage import aggregate_coverage

            coverage = aggregate_coverage(data)
            if coverage:
                lines.extend([coverage, ""])
        lines.extend(_table(data, block, target=(profile_config or {}).get("_output_target", "markdown")))
    elif kind in _DATA_BLOCKS:
        lines.extend(_DATA_BLOCKS[kind](data, block))
    elif kind == "catalog":
        lines.extend(_catalog(block, report_data, data))
    elif kind == "findings":
        lines.extend(_findings(report_data, block))
    elif kind == "kpi":
        from urllib.parse import quote
        from terminator.render.kpi_card import describe, evaluate, format_value

        rows_key = block.get("rows") or next((key for key, rows in data.items() if isinstance(rows, list)
                                             and any(isinstance(row, dict) for row in rows)
                                             and all(row is None or isinstance(row, dict) for row in rows)), "rows")
        card = evaluate(data.get(rows_key), block)
        title = _escape_table(escape(" ".join(str(block.get("title") or "对照指标").split())))
        lines.extend([f"**{title}**", ""])
        if card["problem"]:
            lines.extend([card["problem"], ""])
        else:
            lines.extend(describe(card))
            if card["points"]:
                lines.extend(["| 周期 | 数值 |", "| --- | ---: |"])
                for period, value in card["points"]:
                    label = _escape_table(escape(" ".join(period.split())))
                    lines.append(f"| {label} | {format_value(value)} |")
                lines.append("")
                if block.get("mark_latest") is not False:
                    lines.extend([f"末点：{format_value(card['points'][-1][1])}", ""])
                if (profile_config or {}).get("_output_target", "markdown") != "markdown" and any(v is not None for _, v in card["points"]):
                    cfg = {k: block[k] for k in ("period", "value", "group_field", "group_value", "current", "baseline", "points", "mark_latest") if k in block}
                    cfg["trend"] = True
                    spec = quote(json.dumps({"rows": rows_key, "card": cfg}, ensure_ascii=False), safe="")
                    # The standard chart path puts the same image in HTML and Word.
                    lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|kpi_trend|最近趋势||kpi={spec}", ""])
    elif kind == "chart" and block.get("chart_type") == "bullet":
        from urllib.parse import quote
        from terminator.render.bullet_charts import describe

        display, drawable = describe(data, block)
        if isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"):
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        lines.extend(display)
        if drawable and (profile_config or {}).get("_output_target", "markdown") != "markdown":
            cfg = {k: v for k, v in block.items() if k.startswith("bullet_") or k in ("title", "rows", "chart_type", "color", "limit")}
            encoded = quote(json.dumps(cfg, ensure_ascii=False), safe="")
            lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|bullet_chart|实绩与目标||bullet_chart={encoded}", ""])
    elif kind == "chart" and block.get("chart_type") in ("calendar", "cohort"):
        from urllib.parse import quote
        from terminator.render.state_grids import describe

        display, drawable = describe(data, block)
        if isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"):
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        lines.extend(display)
        if drawable and (profile_config or {}).get("_output_target", "markdown") != "markdown":
            cfg = {k: v for k, v in block.items() if k.startswith(("cal_", "cohort_")) or k in ("title", "rows", "chart_type", "color")}
            encoded = quote(json.dumps(cfg, ensure_ascii=False), safe="")
            title = "日历热力图" if block["chart_type"] == "calendar" else "留存矩阵"
            lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|state_grid|{title}||state_grid={encoded}", ""])
    elif kind == "chart" and block.get("chart_type") in ("histogram", "boxplot"):
        from urllib.parse import quote
        from terminator.render.distribution_charts import describe

        display, drawable = describe(data, block)
        if isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"):
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        lines.extend(display)
        if drawable and (profile_config or {}).get("_output_target", "markdown") != "markdown":
            cfg = {k: v for k, v in block.items() if k.startswith(("hist_", "box_", "dist_")) or k in ("title", "rows", "chart_type", "color")}
            encoded = quote(json.dumps(cfg, ensure_ascii=False), safe="")
            title = "直方图" if block["chart_type"] == "histogram" else "箱线图"
            lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|distribution_chart|{title}||distribution_chart={encoded}", ""])
    elif kind == "chart" and block.get("chart_type") in ("combo", "pareto"):
        from urllib.parse import quote
        from terminator.render.mixed_charts import describe

        display, drawable = describe(data, block)
        if isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"):
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        lines.extend(display)
        if drawable and (profile_config or {}).get("_output_target", "markdown") != "markdown":
            cfg = {k: v for k, v in block.items() if k.startswith(("mixed_", "pareto_")) or k in ("title", "rows", "chart_type", "color", "limit")}
            encoded = quote(json.dumps(cfg, ensure_ascii=False), safe="")
            title = "帕累托图" if block["chart_type"] == "pareto" else "双轴组合图"
            lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|mixed_chart|{title}||mixed_chart={encoded}", ""])
    elif kind == "chart" and block.get("chart_type") in ("treemap", "sunburst"):
        from urllib.parse import quote
        from terminator.render.hierarchy_charts import describe

        display, drawable = describe(data, block)
        if isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"):
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        lines.extend(display)
        if drawable and (profile_config or {}).get("_output_target", "markdown") != "markdown":
            cfg = {k: v for k, v in block.items() if k.startswith("hier_") or k in ("title", "rows", "chart_type", "color")}
            encoded = quote(json.dumps(cfg, ensure_ascii=False), safe="")
            title = "旭日图" if block["chart_type"] == "sunburst" else "矩形树图"
            lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|hierarchy_chart|{title}||hierarchy_chart={encoded}", ""])
    elif kind == "chart" and block.get("chart_type") in ("funnel", "waterfall"):
        from urllib.parse import quote
        from terminator.render.sequence_charts import describe

        display, drawable = describe(data, block)
        if isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"):
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        lines.extend(display)
        if drawable and (profile_config or {}).get("_output_target", "markdown") != "markdown":
            cfg = {k: v for k, v in block.items() if k.startswith(("sequence_", "waterfall_"))
                   or k in ("title", "rows", "limit", "chart_type")}
            encoded = quote(json.dumps(cfg, ensure_ascii=False), safe="")
            title = "步骤漏斗" if block["chart_type"] == "funnel" else "瀑布图"
            lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|sequence_chart|{title}||sequence_chart={encoded}", ""])
    elif kind == "chart" and block.get("chart_type") == "scatter":
        from urllib.parse import quote
        from terminator.render.paired_points import describe_pairs

        display, drawable = describe_pairs(data, block)
        if isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"):
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        lines.extend(display)
        if drawable and (profile_config or {}).get("_output_target", "markdown") != "markdown":
            cfg = {k: block[k] for k in ("title", "rows", "limit", "color", "scatter_x", "scatter_y",
                                         "scatter_group", "scatter_id", "scatter_size", "scatter_size_cap", "scatter_unit") if k in block}
            encoded = quote(json.dumps(cfg, ensure_ascii=False), safe="")
            lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|paired_chart|散点图||paired_chart={encoded}", ""])
    elif kind == "chart" and block.get("chart_type") in ("stack_pct", "donut"):
        from urllib.parse import quote
        from terminator.render.share_charts import describe

        display, drawable = describe(data, block)
        if isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"):
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        lines.extend(display)
        if drawable and (profile_config or {}).get("_output_target", "markdown") != "markdown":
            cfg = {k: block[k] for k in ("chart_type", "title", "rows", "label", "value", "group", "limit", "chart_options", "unit", "color") if k in block}
            encoded = quote(json.dumps(cfg, ensure_ascii=False), safe="")
            title = "环形图" if block["chart_type"] == "donut" else "百分比堆叠"
            lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|share_chart|{title}||share_chart={encoded}", ""])
    elif kind == "chart":
        chart_type = block.get("chart_type", "bar")
        standard = chart_type in ("bar", "pie", "line", "area") and not block.get("group")
        rows_key = block.get("rows")
        if rows_key is None:
            rows_key = next((k for k in ("items", "points", "buckets") if data.get(k)), "items") if standard else "items"
        parts = [
            str(block.get("metric", "")), str(rows_key), str(block.get("label", "key")),
            str(block.get("value", "count")), str(chart_type), str(block.get("title", "")),
            str(block.get("limit", "")),
        ]
        # Inspector saves multiple value fields as a list. The chart spec uses
        # comma-separated keys; a Python list literal would lose both series.
        if chart_type in ("line", "bar") and isinstance(block.get("value"), list):
            parts[3] = ",".join(str(key) for key in block["value"])
        if block.get("group"):
            parts.append(str(block["group"]))
        if block.get("row_key") or block.get("col_key"):
            parts.append(str(block.get("row_key", "")))
            parts.append(str(block.get("col_key", "")))
            parts.append(str(block.get("xlabel", "")))
        options = {k: block[k] for k in ("unit", "xlabel", "ylabel") if block.get(k)}
        options.update(block.get("chart_options") or {})
        if block.get("color"):
            options["color"] = block["color"]
        if standard and block.get("rows") is not None:
            options["strict_rows"] = 1
        split = chart_type in ("bar", "line") and options.get("series_field")
        if split:
            from urllib.parse import quote
            from terminator.render.long_series import align, readable

            labels, series, problem = align(
                data.get(rows_key) or [], parts[2], split, parts[3], chart_type == "line",
                int(parts[6]) if parts[6].isdigit() else 0, options.get("value_order"), options.get("sort_series"),
            )
            if split in (parts[2], parts[3]) or len(parts[3].split(",")) != 1:
                problem = "请分别选择标签、系列和一个数值字段"
            if problem:
                lines.extend([problem, ""])
            elif (profile_config or {}).get("_output_target", "markdown") == "markdown":
                lines.extend(readable(labels, series, parts[5]))
            for key in ("series_field", "sort_series"):
                if key in options:
                    options[key] = quote(str(options[key]), safe="")
        for key, value in options.items():
            parts.append("%s=%s" % (key, value))
        if isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"):
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        if not split or (not problem and (profile_config or {}).get("_output_target", "markdown") != "markdown"):
            lines.extend(["[图表] %s" % "|".join(parts), ""])
            if split and any(None in values for values in series.values()):
                lines.extend(["缺失留空，不计为零；同一类别、同一系列的重复值相加。", ""])
    notes: list[str] = []
    if kind == "table":
        context = table_context_note(block, data)
        if context:
            notes.append(context)
    if block.get("note"):
        note_text = _apply_refs(_scope_text(str(block["note"]), report_data, data, profile_config), numbering)
        notes.append(f"注：{note_text}")
    if kind in _NOTE_KINDS:
        note_line = column_note(
            block,
            (profile_config or {}).get("column_notes") or {},
            table_labels(lines[block_start:]),
        )
        if note_line:
            notes.append(f"口径：{note_line}")
    for note_text in notes:
        lines.extend(['<small style="color:#888;font-size:0.85em;">%s</small>' % note_text, ""])
    if block.get("tail") and kind != "enum":
        lines.extend([_scope_text(str(block["tail"]), report_data, data, profile_config), ""])


def _row_ratios(block: dict[str, Any], count: int) -> list[float]:
    raw = block.get("ratios") or []
    values: list[float] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            value = float(item)
        except (TypeError, ValueError):
            value = 1.0
        values.append(max(0.1, value))
    values = values[:count]
    values.extend([1.0] * (count - len(values)))
    return values


def render_table_section(report_data: dict, narratives: dict, section: Any, profile_config: dict | None = None) -> str:
    section_id = getattr(section, "id", "")
    config = ((profile_config or {}).get("sections") or {}).get(section_id, {})
    lines = ["## %s" % getattr(section, "title", ""), ""]
    if config.get("intro"):
        lines.extend([str(config["intro"]), ""])
    numbering = (profile_config or {}).get("_numbering")
    target = str((profile_config or {}).get("_output_target") or "markdown")
    for block in config.get("blocks", []):
        if str(block.get("type", "")) == "row":
            children = [child for child in block.get("blocks") or [] if isinstance(child, dict)]
            ratios = _row_ratios(block, len(children))
            if target in ("html", "docx") and len(children) > 1:
                lines.append("[并排开始] %s" % "|".join("%g" % value for value in ratios))
                for child in children:
                    lines.append("[并排列]")
                    _render_block_lines(child, report_data, narratives, profile_config, numbering, lines)
                lines.extend(["[并排结束]", ""])
            else:
                for child in children:
                    _render_block_lines(child, report_data, narratives, profile_config, numbering, lines)
            continue
        _render_block_lines(block, report_data, narratives, profile_config, numbering, lines)
    findings_config = config.get("findings")
    if findings_config:
        lines.extend(_findings(report_data, findings_config))
    if config.get("scope"):
        lines.extend(['<small style="color:#888;font-size:0.85em;">数据范围：%s</small>' % _scope_text(str(config["scope"]), report_data, config=profile_config), ""])
    return "\n".join(lines).rstrip() + "\n"

def _scope_text(text: str, report_data: dict, data: dict | None = None, config: dict | None = None) -> str:
    config = config or {}
    metrics = config.get("scope_metrics") or {}
    total_data = _find_metric_result(report_data, metrics.get("total", "sample_total"))
    total = total_data.get("total") if isinstance(total_data, dict) else None
    province_data = _find_metric_result(report_data, metrics.get("regions", "province_dist"))
    provinces: list[str] = []
    if isinstance(province_data, dict):
        provinces = [str(item.get("key")) for item in province_data.get("items") or [] if item.get("key")]
    if len(provinces) > 3:
        scope = str(len(provinces)) + str(config.get("region_unit", "个区域"))
    else:
        scope = "、".join(provinces)
    total_all_data = _find_metric_result(report_data, metrics.get("all", "sample_total_all"))
    total_all = total_all_data.get("total") if isinstance(total_all_data, dict) else None
    month_data = _find_metric_result(report_data, metrics.get("trend", "month_trend_stats"))
    month_count = month_data.get("month_count") if isinstance(month_data, dict) else None
    replacements = {
        "sample_total": str(total) if total is not None else "",
        "sample_total_all": str(total_all) if total_all is not None else (str(total) if total is not None else ""),
        "month_count": str(month_count) if month_count is not None else "",
        "province_scope": scope or "—",
    }

    pool: dict[str, Any] = dict(data or {})
    for match in _TEMPLATE_RE.finditer(text):
        prefix = match.group(1).split(".", 1)[0]
        if prefix in pool or prefix in replacements:
            continue
        found = _field_anywhere(report_data, prefix)
        if found is not None:
            pool[prefix] = found
    # 四个全局键排在后面：块自己的数据里若真有同名字段，以块为准。
    for key, value in replacements.items():
        pool.setdefault(key, value)

    def repl(match: re.Match) -> str:
        key = match.group(1)
        kind = match.group(2) or ""
        if key in replacements and not kind:
            return replacements[key]
        value = _value(pool, key)
        if value is None or value == "":
            # 明确「这个字段没有」，而不是把 `{covered_count}` 原样漏进成品。
            return "—"
        if isinstance(value, bool):
            return "是" if value else "否"
        if kind and isinstance(value, (int, float)):
            formatted = format_scalar(float(value), kind)
            if formatted:
                return formatted
        if isinstance(value, int):
            return _format(value, "int")
        if isinstance(value, float):
            return _format(value, "float")
        if isinstance(value, (list, tuple)):
            return "、".join(str(item) for item in value) if value else "—"
        if isinstance(value, dict):
            return "、".join("%s %s" % (k, v) for k, v in value.items()) if value else "—"
        # `lead` / `tail` / `note` 里引用日期只写原值（`2026-11`），
        # 不套 `_render_text` 的「2026年11月」本地化 ——
        # 那是正文句子的写法，引导行里改成中文会让一句话读起来两种腔调。
        return str(value)

    return _TEMPLATE_RE.sub(repl, text)


def _field_anywhere(report_data: dict, key: str) -> Any:
    """在整份报告里找 `key` 这个字段，返回第一个非 None 的值。

    找的范围和 `_find_metric_result` 一致：`metric_results` → `raw` 各章 →
    **顶层直接放指标结果**。最后一种不是猜测 —— `_find_metric_result` 的
    最后一行就是 `report_data.get(metric_id)`，说明这个布局是支持的，
    漏掉它会让单测里那种「扁平报告」查不到跨指标字段。

    只认 dict 里的一层，不递归：正文里写的前缀就是指标输出的一层键
    （`group_summary_rows`、`rows`），递归会把同名嵌套字段串到别的指标上，
    那比找不到更难查。
    """
    pools: list[dict] = []
    metrics = report_data.get("metric_results")
    if isinstance(metrics, dict):
        pools.extend(v for v in metrics.values() if isinstance(v, dict))
    raw = report_data.get("raw")
    if isinstance(raw, dict):
        for chapter in raw.values():
            if isinstance(chapter, dict):
                pools.extend(v for v in chapter.values() if isinstance(v, dict))
    # 顶层：`{"m_rows": {...}, "m_other": {...}}` 这种扁平布局
    pools.extend(v for v in report_data.values() if isinstance(v, dict))
    pools.append(report_data)
    for pool in pools:
        if key in pool and pool[key] is not None:
            return pool[key]
    return None


def chapter_summary_items(chapter_id: str, report_data: dict, profile_config: dict | None = None) -> str:
    config = ((profile_config or {}).get("chapter_summaries") or {}).get(chapter_id) or []
    parts = []
    for item in config:
        data = _find_metric_result(report_data, str(item.get("metric", "")))
        text = _render_text(str(item.get("text", "")), data).strip()
        if text and text != "—":
            parts.append(text)
    if not parts:
        return ""
    return "；".join(parts) + "。"
