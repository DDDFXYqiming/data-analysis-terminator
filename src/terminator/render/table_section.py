from __future__ import annotations

import json
import re
from html import escape

from typing import Any

from terminator.config.fact_references import PROSE_SLOTS
from terminator.render.finding_references import review_finding_item
from terminator.render.prose_references import report_prose, review_prose
from terminator.render.renderers_core import _escape_table, _find_metric_result
from terminator.render.number_display import alert_color, display_link, display_text, select_rule
from terminator.render.table_cell_marks import cell_mark, mark_legend, mark_rule
from terminator.render.table_data_bars import bar_cell, bar_range
from terminator.render.table_merge import merge_spans
from terminator.render.table_rows import filter_rows, order_table_rows, split_table_row, table_cell
from terminator.render.table_views import present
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
        self._ambiguous: set[tuple] = set()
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
            if self.collect_only and key in self.registry:
                self._ambiguous.add(key)
            self.registry.setdefault(key, label)
        return label

    def is_ambiguous(self, kind: str, title: str) -> bool:
        return (self.chapter, kind, title) in self._ambiguous

    def reference(self, kind: str, title: str) -> str:
        """按标题反查编号。查不到返回空串，调用方保持原占位符。"""
        return self.registry.get((self.chapter, kind, str(title or "")), "")


def _number_only(label: str) -> str:
    return label.split(" ", 1)[1] if " " in label else label


_REF_RE = re.compile(
    r"\{\{(table|figure)_(ref|no)\s*:\s*([^{}]+?)\s*\}\}|\{(table|figure)_(ref|no)\s*:\s*([^{}]+?)\s*\}"
)


def _apply_refs(text: str, numbering: TableNumbering | None) -> str:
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
            return [cell for cell in split_table_row(line) if cell]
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


def table_context_parts(block: dict[str, Any], data: Any) -> list[str]:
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
    measure_slots = data.get("sharedThresholds") if isinstance(data, dict) else None
    if measure_slots:
        from terminator.analysis.shared_thresholds import PURPOSE, published_notes
        from terminator.business_rule_audit import note_use

        visible = [c for c in (block.get("columns") or []) if isinstance(c, dict) and not c.get("header_hidden")]
        for _, fact in published_notes(measure_slots, visible):
            if fact["text"] not in parts:
                parts.append(fact["text"])
            metric = str(block.get("metric") or "")
            note_use(fact, kind=PURPOSE, location=str(block.get("title") or metric), metric=metric)
    return parts


def table_context_note(block: dict[str, Any], data: Any) -> str:
    return " · ".join(table_context_parts(block, data))


def repeated_table_note(note: str, parts: list[str]) -> bool:
    """Compare whole authored notes only; do not guess which different facts are true."""
    def normalize(text: str) -> str:
        text = re.sub(r"\s+", " ", text).strip()
        text = re.sub(r"\s*[:：]\s*", "：", text)
        return text.rstrip("。．.").rstrip()

    normalized = normalize(note).removeprefix("注：")
    return bool(normalized and normalized in {normalize(part) for part in [*parts, " · ".join(parts)]})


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
        if kind in ("percent", "percent2", "pct", "pct2"):
            return "%.2f%%" % float(value)
        if kind in ("percent1", "pct1"):
            return "%.1f%%" % float(value)
        if kind == "hours":
            return "{:,.1f}".format(float(value))
    except (TypeError, ValueError, OverflowError):
        return _escape_table(value)
    return _escape_table(value)


_PCT_KINDS = frozenset({"pct", "percent", "pct2", "percent2"})
_PCT1_KINDS = frozenset({"pct1", "percent1"})
_SIGN_KINDS = frozenset({"signpct", "signpct2"})


def format_scalar(value: float, kind: str, *, display=None, metric: str = "") -> str:
    number = float(value)
    wan = re.fullmatch(r"(?:wan|w)([0-6])?", kind)
    if wan:
        if abs(number) < 10000:
            return "{:,}".format(int(round(number)))
        rule, _ = select_rule(display, metric, {"format": "int"})
        digits = int(wan[1]) if wan[1] is not None else (rule or {}).get("digits", 1)
        return display_text(number / 10000, {"digits": digits, "group": False, "suffix": "万"})
    if kind == "share":
        return "%.2f%%" % (number * 100)
    if kind in _PCT_KINDS:
        return "%.2f%%" % number
    if kind in _PCT1_KINDS:
        return "%.1f%%" % number
    if kind in _SIGN_KINDS:
        return "%+.2f%%" % number
    if kind == "dirpct":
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
    fixed = re.fullmatch(r"fixed([0-6])", kind)
    if fixed:
        return format(number, f",.{fixed[1]}f")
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


def display_table(data: dict[str, Any], block: dict[str, Any]):
    """Resolve the same visible columns and rows for body and routed worksheets."""
    from terminator.render.table_rank_window import select_rank_window

    ranked_window = select_rank_window(data, block)
    if ranked_window is not None:
        raw = block.get("columns") or []
        columns = [c for c in raw if isinstance(c, dict) and isinstance(c.get("key"), str)
                   and c["key"].strip() and not c.get("header_hidden")]
        if not raw:
            source_rows = data.get(block["rows"])
            fields = _table_fields([r for r in source_rows if isinstance(r, dict)] if isinstance(source_rows, list) else [])
            labels = data.get("labels") or {}
            columns = [{"key": k, "label": labels.get(k, k)} for k in fields]
        if raw and not columns:
            raise ValueError("排名表至少需要一列可见列")
        return block["rows"], columns, ranked_window.rows, [], ranked_window.note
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
    if source is None and not ((block.get("strict_row_source") is True or "row_filter" in block)
                               and block.get("rows") is not None):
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
    mode = block["table_view"].get("mode") if isinstance(block.get("table_view"), dict) else None
    if mode != "groups":
        rows = order_table_rows(rows, block)
    count = len(rows)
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
    from terminator.business_rule_audit import note_use
    from terminator.business_rules import ranking_table

    from terminator.business_rule_subtable import subtable_display

    sample=subtable_display(data,block) if not view else None
    if sample and "rows" in sample:
        rows=sample["rows"]
        note_use(sample, kind="sample", location=str(block.get("title") or block.get("business_sample_id") or ""),
                 metric=str(block.get("metric") or ""))
    business_rank=ranking_table(data,block) if not view and not (sample and "rows" in sample) else None
    if business_rank and "rows" in business_rank:
        rows=business_rank["rows"]
        note_use(data["businessRanking"], kind="ranking", location=str(block.get("title") or block.get("metric") or ""),
                 metric=str(block.get("metric") or ""))
        columns=[business_rank["column"],*columns]
    ranking = next((rule for c in columns if (rule := spark_rule(c)) and rule.get("order") == "latest_desc"), None)
    if not block.get("table_order") and not (business_rank and "rows" in business_rank):
        rows = sort_sparks(rows, ranking)
    pivot = data.get("pivotSeries")
    if not view:
        totals = [r for r in rows if r.get("pivot_kind") == "汇总"] if pivot else []
        if totals:
            rows = [r for r in rows if r.get("pivot_kind") != "汇总"]
        count = len(rows)
        if not block.get("limit_unbounded"):
            rows = rows[:int(block.get("limit", 2000 if pivot else 200))]
        shown = len(rows)
        if totals:
            rows = rows + totals
    elif mode == "join_months":
        shown = count = len(rows)  # Counts now refer to distinct objects, not the original monthly detail.
    else:
        shown = min(count, len(rows) if block.get("limit_unbounded") else int(block.get("limit") or 200))
    note = ""
    if shown < count and mode != "groups" and block.get("show_limit_note", True):
        order = block["table_order"] if isinstance(block.get("table_order"), dict) else {}
        by = "按趋势末值降序" if ranking else "按数据原始顺序"
        if order.get("key"):
            label = next((c.get("label") or c["key"] for c in raw or [] if isinstance(c, dict)
                          and c.get("key") == order["key"]), order["key"])
            by = f"按{label}{'降序' if order.get('direction') == 'desc' else '升序'}"
        note = f"共 {count} 条，{by}展示前 {shown} 条。"
    if business_rank:
        note=" ".join(filter(None,(business_rank.get("note") or business_rank.get("review"),note)))
    if sample:
        note=" ".join(filter(None,(sample.get("note") or sample.get("review"),note)))
    return key, columns, rows, keep_next, note


def _table(data: dict[str, Any], block: dict[str, Any], *, target: str = "markdown", display=None) -> list[str]:
    html_bars = target == "html"
    key, columns, rows, keep_next, limit_note = display_table(data, block)
    if block.get("province_column"):
        from terminator.render.table_provinces import append_column

        columns, rows = append_column(columns, rows, block, data)
    metric = str(block.get("metric") or "")
    display_rules = [select_rule(display, metric, column)[0] for column in columns]

    def cell_label(value, index: int) -> str:
        column = columns[index]
        kind = column.get("format", "text")
        rule = display_rules[index]
        if rule is None:
            return _format(value, str(kind))
        return _plain_mark(display_text(value, rule, kind), markdown=target == "markdown")

    groups = [str(c.get("header_group") or "").strip() for c in columns]
    trends = [spark_rule(column) for column in columns]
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
    merge_keys = [column["key"] if column.get("merge") and not trend else None
                  for column, trend in zip(columns, trends)]
    keys = list(dict.fromkeys(key for key in merge_keys if key is not None))
    spans_by_key = merge_spans(rows, keys) if keys and target in ("html", "docx") else {}
    merges_payload = [list(spans_by_key.get(key, {}).items()) if key else [] for key in merge_keys]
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
    if (not rows or not columns) and block.get("table_rank_window") is not None:
        title = render_block_title(block, data, numbered=False)
        return title + [_plain_mark(limit_note, markdown=target == "markdown"), ""]
    title = render_block_title(block, data)
    if not rows or not columns:
        return title + [str(block.get("empty_text", "暂无数据。")), ""]
    # For Word the table title is a structural caption, not an unrelated
    # paragraph; HTML and Markdown still consume the original title lines.
    caption = title[0][2:-2] if target == "docx" and title else ""
    lines = [] if caption else title
    style_links = [rule if rule and rule.get("kind") == "link" else None for rule in display_rules]
    style_alerts = [rule if rule and ("alert_below" in rule or "alert_above" in rule) else None for rule in display_rules]
    table_links = [[display_link(table_cell(row, c["key"]), rule) for c, rule in zip(columns, style_links)]
                   for row in rows] if any(style_links) else []
    table_alerts = [[alert_color(table_cell(row, c["key"]), rule) for c, rule in zip(columns, style_alerts)]
                    for row in rows] if any(style_alerts) else []
    show_visual = html_bars and (has_bars or has_marks or has_trends)
    emit_styles = show_visual or (target in ("html", "docx") and (has_merges or has_locks or any(groups) or table_links or table_alerts))
    if emit_styles or caption or (target == "docx" and (keep_next or isinstance(block.get("repeat_headers"), bool))):
        styles: dict[str, Any] = {}
        if caption:
            styles["caption"] = caption
            numbering = block.get("_numbering")
            if len(caption) <= 24 and isinstance(numbering, TableNumbering) and numbering.enabled:
                styles["caption_center"] = True
        if table_links:
            styles["display_links"] = table_links
        if table_alerts:
            styles["display_alerts"] = table_alerts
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
        if isinstance(block.get("repeat_headers"), bool) and (any(groups) or target == "docx"):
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
                    latest = cell_label(table_cell(row, fields[last]), column_index)
                    if html_bars:
                        cells.append(latest)
                    else:
                        start = cell_label(table_cell(row, fields[first]), column_index)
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
            label = cell_label(value, column_index)
            if target == "markdown":
                link = table_links[row_index][column_index] if table_links else None
                if link:
                    from urllib.parse import quote

                    target_link = quote(link, safe=":/?#[]@!$&'*+,;=%~")
                    label = f"[{label}]({target_link})"
                if table_alerts and table_alerts[row_index][column_index]:
                    label += "（超出显示阈值）"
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
    if limit_note:
        lines.extend([_plain_mark(limit_note, markdown=target == "markdown"), ""])
    return lines


def _ranked(data: dict[str, Any], block: dict[str, Any]) -> list[str]:
    key = str(block.get("rows", ""))
    rows = data.get(key) if key else None
    if rows is None:
        rows = data.get("items") or data.get("points") or []
    lines: list[str] = []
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


def _stats(data: dict[str, Any], block: dict[str, Any], *, display=None) -> list[str]:
    stats = data.get("stats") or {}
    percentiles = data.get("percentiles") or {}
    labels = block.get("labels") or {}
    items = block.get("items")
    if items is None:
        items = [{"key": key, "label": labels.get(key, label)} for label, key in (
            (block.get("count_label", "数量"), "count"), ("平均值", "avg"), ("中位数(P50)", "50.0"),
            ("P95", "95.0"), ("最大值", "max"))]
    lines = render_block_title(block, data)
    lines.extend(["| 指标 | 数值 |", "| --- | ---: |"])
    for item in items:
        key = item.get("key", "")
        if key in data:
            value = data[key]
        elif key in stats:
            value = stats[key]
        elif key in percentiles:
            value = percentiles[key]
        else:
            continue
        legacy = item.get("format") or ("hours" if key != "count" else "int")
        rule, _ = select_rule(display, str(block.get("metric", "")), {
            "format": legacy, "number_display": item.get("number_display") or block.get("number_display"),
        })
        formatted = display_text(value, rule, legacy) if rule else _format(value, legacy)
        lines.append("| %s | %s |" % (_escape_table(item.get("label", key)), _escape_table(formatted)))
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


def _render_text(template: str, data: dict[str, Any], *, display=None, metric: str = "") -> str:
    def repl(match: re.Match) -> str:
        key = match.group(1)
        kind = match.group(2) or ""
        value = _value(data, key)
        if value is None:
            return "—"
        if isinstance(value, bool):
            return "是" if value else "否"
        if kind and isinstance(value, (int, float)):
            formatted = format_scalar(float(value), kind, display=display, metric=metric)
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
        if isinstance(value, (list, tuple)):
            return "、".join(str(item) for item in value) if value else "—"
        if isinstance(value, dict):
            return "、".join("%s %s" % (k, v) for k, v in value.items()) if value else "—"
        text = str(value)
        if re.fullmatch(r"\d{4}-\d{2}", text):
            return "%s年%d月" % (text[:4], int(text[5:7]))
        return text

    return _TEMPLATE_RE.sub(repl, str(template))


def _findings(report_data: dict[str, Any], block: dict[str, Any], *, display=None, section=None,
              numbering=None, position="") -> list[str]:
    from terminator.report_findings import note, note_check
    from terminator.render.prose_anchors import binder
    lines: list[str] = []
    default_metric = str(block.get("metric", ""))
    title = str(block.get("title") or "核心发现")
    final = numbering is None or not numbering.collect_only
    rendered = []
    for index, item in enumerate(block.get("items", []), 1):
        metric_id = str(item.get("metric") or default_metric)
        data = _find_metric_result(report_data, metric_id)
        source = item.get("text")
        reviewed, used_explanation = review_finding_item(
            str(source) if source is not None else None, data, display=display, metric=metric_id,
            numbering=numbering, bind_field=binder(section, position, f"finding:{index}", numbering),
            lookup=lambda mid: _find_metric_result(report_data, mid))
        if final:
            for issue in reviewed["issues"]:
                reference = issue["ref"]
                if issue["kind"] == "manual_review":
                    reference = f"第 {index} 条 · {reference}"
                note_check(section, title, issue.get("metric") or metric_id, kind=issue["kind"],
                           reference=reference, reason=issue["reason"], category=issue.get("category"))
            if used_explanation:
                note(section, metric_id, data)
        if reviewed["text"]:
            rendered.append(reviewed["text"])
    if not rendered:
        return []
    lines.extend(["**%s**" % block.get("title", "核心发现"), ""])
    if block.get("paragraph") is True:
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
                _render_text(str(item.get("note", item.get("desc", ""))), metric_data),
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
    def matrix_row(cells: list[Any]) -> str:
        return "| " + " | ".join(_escape_table(value) for value in cells) + " |"

    total_label = block.get("total_label", "合计")
    lines.append(matrix_row([outer_label, *columns, total_label]))
    lines.append("| --- | %s%s |" % ("---: | " * len(columns), "---:"))
    for key in [str(item.get("key")) for item in items]:
        cells = [_format(matrix.get(key, {}).get(name, 0), "int") for name in columns]
        lines.append(matrix_row([key, *cells, _format(outer_totals.get(key, 0), "int")]))
    column_totals = [_format(totals[name], "int") for name in columns]
    lines.append(matrix_row([total_label, *column_totals, _format(sum(outer_totals.values()), "int")]))
    lines.append("")
    return lines

def _fields(data: dict[str, Any], block: dict[str, Any], *, display=None, markdown: bool = True) -> list[str]:
    lines = ["| %s | %s |" % (block.get("name_label", "指标"), block.get("value_label", "数值")), "| --- | ---: |"]
    for item in block.get("items", []):
        key = str(item.get("key", ""))
        raw = _value(data, key)
        if isinstance(raw, dict):
            raw = raw.get(item.get("pick", "count"))
        accent = key in ("mom_pct", "growth") or "环比" in str(item.get("label", ""))
        kind = item.get("format") or ("percent" if accent else "text")
        rule, _ = select_rule(display, str(block.get("metric") or ""), {**item, "format":kind})
        label = _format(raw, str(item.get("format", "text"))) if rule is None else _plain_mark(
            display_text(raw, {"sign": bool(accent and type(raw) in (int, float) and raw > 0), **rule}, kind), markdown=markdown
        )
        lines.append("| %s | %s |" % (item.get("label", key), label))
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
TABLE_BLOCK_TYPES = frozenset(_DATA_BLOCKS) | {"scope", "text", "summary", "template", "catalog", "findings", "chart", "row", "kpi", "evidence_paragraphs"}


def scope_template(block: dict, data: dict) -> str:
    for value in (block.get("text"), data.get("scope"), data.get("text"), block.get("empty_text")):
        if isinstance(value, str) and value.strip():
            return value
    return "本节暂无口径说明。"


def scope_preview(block: dict, data: dict, results: dict, config: dict) -> dict:
    text = scope_template(block, data)
    report = {"metric_results": results}
    values = {key: _scope_text(key, report, data, config, metric=str(block.get("metric", "")))
              for key in dict.fromkeys(match.group(0) for match in _TEMPLATE_RE.finditer(text))}
    return {"text": text, "values": values}


def _template_copy(text: str, data: dict, display, metric: str) -> str:
    for key, value in data.items():
        if isinstance(value, (str, int, float)):
            text = text.replace("{%s}" % key, _format(value, "int" if isinstance(value, int) else "text"))
    return _TEMPLATE_RE.sub(
        lambda m: _render_text(m[0], data, display=display, metric=metric) if m[2] else _template_value(data, m),
        text,
    )


def _prose_legacy(block: dict, report_data: dict, data: dict, config: dict):
    metric = str(block.get("metric") or "")
    if block.get("type") == "template":
        return lambda copy: _template_copy(copy, data, config.get("_number_display"), metric)
    return lambda copy: _scope_text(copy, report_data, data, config, metric=metric)


def block_prose_preview(block: dict, data: dict, results: dict, config: dict, lookup, *,
                        titles: dict, numbering_enabled: bool, fetched: bool) -> dict:
    if block.get("ledger_only"):
        return {}
    kind = block.get("type", "table")
    legacy = _prose_legacy(block, {"metric_results": results}, data, config)
    resolved = {}
    for slot in PROSE_SLOTS.get(kind, ()):
        if slot == "text" and kind == "scope":
            source = scope_template(block, data)
        else:
            source = block.get(slot)
        if isinstance(source, str) and source:
            resolved[slot] = review_prose(source, slot=slot, lookup=lookup, render_legacy=legacy,
                                         display=config.get("_number_display"), preview_titles=titles,
                                         numbering_enabled=numbering_enabled, fetched=fetched,
                                         authored=kind != "scope" or bool(block.get("text")))
    return resolved


def _render_block_lines(
    block: dict[str, Any],
    report_data: dict,
    narratives: dict,
    profile_config: dict | None,
    numbering: Any,
    lines: list[str],
    section: Any = None,
    position: str = "",
    *, local_word: bool = True,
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
    metric = str(block.get("metric") or "")
    data = _find_metric_result(report_data, metric)
    config = profile_config or {}
    from terminator.render.word_pagination import policies, strip_markers

    word = config.get("_word_local_controls") if local_word and not getattr(numbering, "collect_only", False) else None
    local = policies(block) if word is not None else {}
    table_owner = object() if kind == "table" and local.get("note") else None

    def placement(kind, slot, **kwargs):
        if word is not None:
            word.add(lines, kind, local.get(slot), **kwargs)

    def prose(source: str, slot: str) -> str:
        return report_prose(strip_markers(source), block=block, section=section, position=position, slot=slot,
                            lookup=lambda mid: _find_metric_result(report_data, mid),
                            render_legacy=_prose_legacy(block, report_data, data, config),
                            display=config.get("_number_display"), numbering=numbering,
                            authored=kind != "scope" or bool(block.get("text")))

    figure_group = kind == "chart" and bool(local.get("figure_group")) and config.get("_charts_enabled", True)
    figure_emitted = False
    figure_lead = prose(str(block["lead"]), "lead") if figure_group and block.get("lead") else ""
    figure_note = (f"注：{prose(str(block['note']), 'note')}"
                   if figure_group and block.get("note") and not local.get("note") else "")

    def place_figure(*, caption_above=False, first=True, last=True, physical=None, range_text=""):
        nonlocal figure_emitted
        if not (figure_group or physical or range_text):
            placement("figure", "caption", caption_above=caption_above)
            return
        figure_emitted = True
        word.add(lines, "figure", local.get("caption") if first else None, caption_above=caption_above,
                 figure_group=figure_group, figure_lead=figure_lead if first else "",
                 figure_note=figure_note if last else "", figure_range=range_text,
                 figure_width=physical[0] if physical else None, figure_continued=not first)

    if kind == "evidence_paragraphs":
        from terminator.render.evidence_paragraphs import render

        auxiliary = _find_metric_result(report_data, block["aux_evidence_metric"]) if block.get("aux_evidence_metric") else None
        lines.extend(render(block, data, section, position, numbering, config.get("_number_display"), auxiliary,
                            config.get("_evidence_sheet_names")))
        return
    if kind in ("text", "scope"):
        source = scope_template(block, data) if kind == "scope" else str(block.get("text", ""))
        body = prose(source, "text")
        if kind == "text" and block.get("history_emphasis"):
            from .raster_evidence import INLINE_MARKER

            body = "\n".join(line + INLINE_MARKER if "**" in line else line for line in body.split("\n"))
        if body.strip():
            placement("paragraph", "body")
        lines.extend([body, ""])
        if kind == "text" and block.get("history_raster"):
            from .raster_evidence import image_markdown

            image = image_markdown(block["history_raster"], block.get("history_caption"))
            if image:
                lines.extend([image, ""])
        return
    if block.get("lead") and kind != "enum" and not figure_group:
        source = str(block["lead"])
        lines.extend([prose(source, "lead") if kind in ("table", "chart") else
                      _scope_text(source, report_data, data, profile_config), ""])
    if kind == "summary":
        from terminator.report_findings import note, note_check

        metric = str(block.get("metric") or "")
        text = str(data.get("text") or "").strip()
        if numbering is None or not numbering.collect_only:
            note(section, metric, data)
            if data.get("_finding_status") == "complete" and text and note_check(
                section, str(block.get("title") or "小节摘要"), metric, kind="manual_review", category="model",
                reason="模型已生成解读；口径、排名及原因仍需以本节统计为准",
            ):
                text += "〔模型解读待核对〕"
        lines.extend([text or str(block.get("empty_text", "")), ""])
        if block.get("tail"):
            lines.extend([_scope_text(str(block["tail"]), report_data, data, profile_config), ""])
        return
    if kind == "template":
        body = prose(str(block.get("text", "")), "text").strip()
        if body:
            placement("paragraph", "body")
        lines.extend([body, ""])
        return
    if kind == "table":
        if block.get("province_column"):
            from terminator.render.table_provinces import with_lookup

            data = with_lookup(data, block, _find_metric_result(report_data, block["province_column"]["metric"]))
        if (data.get("calendarSeries") or data.get("rankSeries") or data.get("pivotSeries") or data.get("scopeSeries")) and data.get("scope"):
            lines.extend([_plain_mark(str(data["scope"]), markdown=True), ""])
        if data.get("groupCoverage"):
            from terminator.render.aggregate_coverage import aggregate_coverage

            coverage = aggregate_coverage(data)
            if coverage:
                lines.extend([coverage, ""])
        placement("table", "caption", data_rows=local.get("data_rows"), table_owner=table_owner)
        lines.extend(_table(data, block, target=(profile_config or {}).get("_output_target", "markdown"),
                            display=(profile_config or {}).get("_number_display")))
    elif kind == "fields":
        config = profile_config or {}
        lines.extend(_fields(data, block, display=config.get("_number_display"), markdown=config.get("_output_target") not in ("html","docx")))
    elif kind == "stats":
        lines.extend(_stats(data, block, display=(profile_config or {}).get("_number_display")))
    elif kind in _DATA_BLOCKS:
        lines.extend(_DATA_BLOCKS[kind](data, block))
    elif kind == "catalog":
        lines.extend(_catalog(block, report_data, data))
    elif kind == "findings":
        lines.extend(_findings(report_data, block, display=(profile_config or {}).get("_number_display"),
                               section=section, numbering=numbering, position=position))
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
            stacked = (profile_config or {}).get("_output_target") in ("html", "docx")
            lines.extend(describe(card, stacked=stacked))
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
        target = (profile_config or {}).get("_output_target", "markdown")
        numbered = isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title")
        if numbered:
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        if target == "markdown" or not drawable or (target == "docx" and not profile_config.get("_charts_enabled", True)):
            lines.extend(display[2:] if numbered else display)
        else:
            if target == "html" and not numbered:
                lines.extend(display[:2])
            cfg = {k: block[k] for k in ("chart_type", "title", "rows", "label", "value", "group", "limit", "chart_options", "unit", "color") if k in block}
            encoded = quote(json.dumps(cfg, ensure_ascii=False), safe="")
            title = "环形图" if block["chart_type"] == "donut" else "百分比堆叠"
            placement("figure", "caption", caption_above=bool(numbered))
            lines.extend([f"[图表] {block.get('metric', '')}|items|key|count|share_chart|{title}||share_chart={encoded}", ""])
    elif kind == "chart" and block.get("chart_type") == "heat":
        from urllib.parse import quote

        from terminator.render.matrix_chart import WORD_MODES, view, word_block_plan, word_panels

        matrix = view(data, block)
        target = config.get("_output_target", "markdown")
        numbered = bool(isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"))
        if numbered:
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        if matrix.rows and target in ("html", "docx") and (target != "docx" or config.get("_charts_enabled", True)):
            width = float(config.get("_chart_paper_width") or 16)
            if not local_word:
                width *= 0.5
            options = block.get("chart_options") or {}
            paper = config.get("_chart_paper")
            mode = options.get("word_matrix_mode")
            plan = None
            if (target == "docx" and local_word and paper and isinstance(mode, str) and mode in WORD_MODES):
                plan = word_block_plan(matrix, block, paper, lead=figure_lead, note=figure_note)
            panels = (plan.panels if plan is not None else word_panels(matrix, width)) if target == "docx" else [
                (0, len(matrix.rows), 0, len(matrix.cols))]
            fields = ("title", "rows", "row_key", "col_key", "value", "unit", "chart_options", "color")
            encoded = {key: block[key] for key in fields if key in block}
            for index, panel in enumerate(panels, 1):
                physical = plan.image(panel) if plan else None
                spec = quote(json.dumps({"config": encoded, "panel": panel, "part": index, "count": len(panels),
                                         **({"physical": physical} if physical else {})},
                                        ensure_ascii=False), safe="")
                if plan and word is not None:
                    rs, re, cs, ce = panel
                    shown = (f"{'首幅' if index == 1 else '续图'} {index}/{len(panels)}"
                             f" · 行 {rs+1}–{re} · 列 {cs+1}–{ce}") if len(panels) > 1 else ""
                    place_figure(caption_above=numbered and index == 1, first=index == 1,
                                 last=index == len(panels), physical=physical, range_text=shown)
                elif index == 1:
                    place_figure(caption_above=numbered, last=len(panels) == 1)
                elif figure_group and index == len(panels):
                    place_figure(first=False, last=True)
                captioned = "|captioned=1" if numbered else ""
                lines.extend([f"[图表] {metric}|items|key|count|matrix_heat|矩阵图||matrix_chart={spec}{captioned}", ""])
            if plan and plan.note:
                lines.extend([plan.note, ""])
        elif not numbered and block.get("title"):
            lines.extend(render_block_title(block, data, numbered=False))
        lines.extend([matrix.note, ""])
    elif kind == "chart":
        chart_type = block.get("chart_type", "bar")
        standard = chart_type == "line" or (chart_type in ("bar", "pie", "area") and not block.get("group"))
        rows_key = block.get("rows")
        if rows_key is None:
            rows_key = next((k for k in ("items", "points", "buckets") if data.get(k)), "items") if standard else "items"
        parts = [
            str(block.get("metric", "")), str(rows_key), str(block.get("label", "key")),
            str(block.get("value", "count")), str(chart_type), str(block.get("title", "")),
            str(block.get("limit", "")),
        ]
        if chart_type in ("line", "bar") and isinstance(block.get("value"), list):
            parts[3] = ",".join(str(key) for key in block["value"])
        if chart_type != "line" and block.get("group"):
            parts.append(str(block["group"]))
        if chart_type != "line" and (block.get("row_key") or block.get("col_key")):
            parts.append(str(block.get("row_key", "")))
            parts.append(str(block.get("col_key", "")))
            parts.append(str(block.get("xlabel", "")))
        options = {k: block[k] for k in ("unit", "xlabel", "ylabel") if block.get(k)}
        options.update(block.get("chart_options") or {})
        if block.get("color"):
            options["color"] = block["color"]
        if standard and block.get("rows") is not None:
            options["strict_rows"] = 1
        line_problem = ""
        if chart_type == "line":
            from terminator.render.long_series import line_series_field

            field, line_problem = line_series_field(options.get("series_field"), block.get("group"))
            if field:
                options["series_field"] = field
            elif not line_problem:
                options.pop("series_field", None)
        split = chart_type in ("bar", "line") and options.get("series_field")
        if line_problem:
            lines.extend([line_problem, ""])
        elif split:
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
        from terminator.render.chart_marks import decoration, encode, facet_decoration

        options.pop("point_decoration", None)
        options.pop("facet_decoration", None)
        facet_notes = []
        if chart_type == "line" and split and not line_problem and not problem and options.get("line_layout") == "facet":
            facet_notes = facet_decoration(block, data.get(rows_key) or [], str(rows_key), parts[2], parts[3],
                                           split, labels, series)
            if facet_notes:
                # Stable selected keys and already-resolved numbers, never a post-render row index.
                options["facet_decoration"] = encode(facet_notes)
        decor, marks = decoration(block, options, data, str(rows_key), parts[2], parts[3], str(chart_type),
                                  int(parts[6]) if parts[6].isdigit() else 0)
        if decor:
            options["point_decoration"] = encode(decor)
        numbered_title = bool(isinstance(numbering, TableNumbering) and numbering.enabled and block.get("title"))
        if numbered_title:
            options["captioned"] = 1
        for key, value in options.items():
            parts.append("%s=%s" % (key, value))
        if numbered_title:
            lines.extend(render_block_title({**block, "kind": "figure"}, data))
        elif block.get("verify_chart_data") is True and config.get("_output_target", "markdown") == "markdown":
            # A named, visible caption anchors the published series when numbering is off.
            lines.extend(render_block_title(block, data, numbered=False))
        if not line_problem and (not split or (not problem and config.get("_output_target", "markdown") != "markdown")):
            place_figure(caption_above=numbered_title)
            lines.extend(["[图表] %s" % "|".join(parts), ""])
            if split and any(None in values for values in series.values()):
                lines.extend(["缺失留空，不计为零；同一类别、同一系列的重复值相加。", ""])
        for mark in facet_notes:
            from terminator.render.chart_docx import _line_value_label

            group, label, note = (_plain_mark(" ".join(str(mark[key]).split()), markdown=True)
                                  for key in ("series", "label", "note"))
            amount = _line_value_label(mark["value"], str(options.get("unit") or ""))
            change = _line_value_label(mark["change"], "%") if mark["change"] is not None else "—"
            change_note = f"；变化率 {change}" if isinstance(block.get("chart_annotation"), dict) and block["chart_annotation"].get("change_field") else ""
            lines.extend([f"标记 {mark['number']} · {group} / {label}：{amount}{change_note}"
                          + (f"；{note}" if note else ""), ""])
        for label, number, note in marks:
            shown_label = _plain_mark(" ".join(label.split()), markdown=True)
            shown_note = _plain_mark(note or "人工标记", markdown=True)
            lines.extend([f"标记 {number} · {shown_label}：{shown_note}", ""])
    if figure_lead and not figure_emitted:
        lines[block_start:block_start] = [figure_lead, ""]
    notes: list[str] = []
    context_parts = table_context_parts(block, data) if kind == "table" else []
    if context_parts:
        notes.append(" · ".join(context_parts))
    if figure_note:
        if not figure_emitted:
            notes.append(figure_note)
    elif block.get("note"):
        source = str(block["note"])
        note_text = (prose(source, "note") if kind in ("table", "chart") else
                     _apply_refs(_scope_text(source, report_data, data, profile_config), numbering))
        # Still evaluate report_prose above: skipping duplicate display must not skip audit checks.
        if not repeated_table_note(source, context_parts):
            notes.append(f"注：{note_text}")
    if kind in _NOTE_KINDS:
        note_line = column_note(
            block,
            (profile_config or {}).get("column_notes") or {},
            table_labels(lines[block_start:]),
        )
        if note_line:
            notes.append(f"口径：{note_line}")
    if notes:
        placement("note", "note", table_owner=table_owner)
    for note_text in notes:
        lines.extend(['<small style="color:#888;font-size:0.85em;">%s</small>' % note_text, ""])
    if block.get("tail") and kind != "enum":
        source = str(block["tail"])
        lines.extend([prose(source, "tail") if kind in ("table", "chart") else
                      _scope_text(source, report_data, data, profile_config), ""])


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
    from terminator.render.cross_ledger_route import evidence_sheet_refs, evidence_sheets, output_blocks

    section_id = getattr(section, "id", "")
    sections = (profile_config or {}).get("sections") or {}
    config = sections.get(section_id, {})
    linked = {ref for block in output_blocks(config.get("blocks") or ()) for ref in evidence_sheet_refs(block)}
    if linked:
        profile_config = {**(profile_config or {}), "_evidence_sheet_names": evidence_sheets(
            sections, lambda key: _find_metric_result(report_data, key), selected=linked)}
    lines = ["## %s" % getattr(section, "title", ""), ""]
    if config.get("intro"):
        lines.extend([str(config["intro"]), ""])
    numbering = (profile_config or {}).get("_numbering")
    target = str((profile_config or {}).get("_output_target") or "markdown")
    for index, block in enumerate(config.get("blocks", []), 1):
        position = f"第 {index} 块"
        if str(block.get("type", "")) == "row":
            if block.get("delivery_mode") == "hidden":
                continue
            children = [child for child in block.get("blocks") or [] if isinstance(child, dict)]
            ratios = _row_ratios(block, len(children))
            visible = [(column, child, ratio) for column, (child, ratio) in enumerate(zip(children, ratios, strict=True), 1)
                       if not (child.get("delivery_mode") in ("ledger", "hidden") and child.get("ledger_only"))]
            if target in ("html", "docx") and len(visible) > 1:
                lines.append("[并排开始] %s" % "|".join("%g" % ratio for _, _, ratio in visible))
                for column, child, _ in visible:
                    lines.append("[并排列]")
                    _render_block_lines(child, report_data, narratives, profile_config, numbering, lines, section,
                                        f"{position}第 {column} 列", local_word=False)
                lines.extend(["[并排结束]", ""])
            else:
                for column, child, _ in visible:
                    _render_block_lines(child, report_data, narratives, profile_config, numbering, lines, section,
                                        f"{position}第 {column} 列", local_word=len(children) < 2
                                        or target not in ("html", "docx"))
            continue
        _render_block_lines(block, report_data, narratives, profile_config, numbering, lines, section, position)
    findings_config = config.get("findings")
    if findings_config:
        lines.extend(_findings(report_data, findings_config, display=(profile_config or {}).get("_number_display"),
                               section=section, numbering=numbering, position="旧版发现"))
    if config.get("scope"):
        lines.extend(['<small style="color:#888;font-size:0.85em;">数据范围：%s</small>' % _scope_text(str(config["scope"]), report_data, config=profile_config), ""])
    return "\n".join(lines).rstrip() + "\n"

def _scope_text(text: str, report_data: dict, data: dict | None = None, config: dict | None = None, *, metric: str = "") -> str:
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
        "sample_total": total if total is not None else "",
        "sample_total_all": total_all if total_all is not None else (total if total is not None else ""),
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
    for key, value in replacements.items():
        pool.setdefault(key, value)

    def repl(match: re.Match) -> str:
        key = match.group(1)
        kind = match.group(2) or ""
        if key in replacements and not kind:
            return str(replacements[key])
        value = _value(pool, key)
        if value is None or value == "":
            return "—"
        if isinstance(value, bool):
            return "是" if value else "否"
        if kind and isinstance(value, (int, float)):
            formatted = format_scalar(float(value), kind, display=config.get("_number_display"), metric=metric)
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
        return str(value)

    return _TEMPLATE_RE.sub(repl, text)


def _field_anywhere(report_data: dict, key: str) -> Any:
    pools: list[dict] = []
    metrics = report_data.get("metric_results")
    if isinstance(metrics, dict):
        pools.extend(v for v in metrics.values() if isinstance(v, dict))
    raw = report_data.get("raw")
    if isinstance(raw, dict):
        for chapter in raw.values():
            if isinstance(chapter, dict):
                pools.extend(v for v in chapter.values() if isinstance(v, dict))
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
