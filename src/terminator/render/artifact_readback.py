"""Bounded read-back of explicitly paired, ordinary body tables and XLSX sheets."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Any

_MAX_ROWS = 5000
_MAX_COLS = 40
_MAX_PAIRS = 24
_MAX_BYTES = 24 * 1024 * 1024
_KEY = re.compile(r"[A-Za-z_][\w-]*", re.ASCII)
_PLAIN = re.compile(r"[^<>|*_\\`\r\n]+")
_CONTINUATION = re.compile(r"（续表 [0-9]+/[0-9]+）$")
_FORMATS = {"text", "int", "float", "hours", "percent", "percent1", "percent2", "pct", "pct1", "pct2"}
_UNSUPPORTED = (
    "nested", "table_view", "province_column", "business_sample_id", "business_rank",
)
_DECORATED = ("merge", "header_group", "header_hidden", "trend", "sparkline", "threshold", "data_bar", "cell_mark")
_VARIANTS = ("pivotSeries", "rankSeries", "scopeSeries", "calendarSeries", "businessRanking", "businessSubtable", "_column_placeholders")


@dataclass
class Pair:
    section: Any
    chapter: str
    block: dict
    sheet: str
    in_row: bool

    def receipt(self, fmt: str, status: str, reason: str, *, path: Path | None = None, rows: int = 0) -> dict:
        return {
            "sectionId": str(self.section.id)[:140], "sectionTitle": str(self.section.title)[:240],
            "table": str(self.block.get("title") or "未命名表格")[:140], "sheet": self.sheet[:140],
            "format": fmt, "file": path.name[:200] if path else "", "status": status,
            "rows": rows, "reason": reason,
        }


def _section_blocks(profile: dict, spec):
    configured = (profile.get("render", {}).get("content_templates") or {}).get("sections") or {}
    for chapter in spec.chapters:
        for section in chapter.sections:
            if section.renderer != "table_section":
                continue
            for block in (configured.get(section.id) or {}).get("blocks") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "row":
                    for child in block.get("blocks") or []:
                        if isinstance(child, dict):
                            yield chapter, section, child, True
                else:
                    yield chapter, section, block, False


def _sheet_candidates(render: dict, sheet: str):
    for name, definition in (render.get("ledgers") or {}).items():
        for config in definition.get("sheets") or []:
            expected = str(config.get("sheet_name") or config.get("title") or name)[:31]
            if expected.casefold() == sheet.casefold():
                yield definition.get("metric"), config, expected


def _plain(value: Any) -> bool:
    return isinstance(value, str) and bool(_PLAIN.fullmatch(value)) and value == value.strip()


def _scalar(value: Any) -> bool:
    return value is None or value == "" or (
        isinstance(value, str) and _plain(value) and not value.startswith("=")
    ) or isinstance(value, (int, float, bool)) and (not isinstance(value, float) or math.isfinite(value))


def _prepare(pair: Pair, profile: dict, report: dict, all_blocks: list) -> tuple[list, list, list, list]:
    from terminator.render.ledger_rows import excel_value, select_ledger_rows
    from terminator.render.number_display import select_rule
    from terminator.render.renderers_core import _find_metric_result
    from terminator.render.table_rows import filter_rows, order_table_rows, path_value
    from terminator.render.table_section import _format

    render = profile.get("render") or {}
    block = pair.block
    title = block.get("title")
    if (pair.in_row or not _plain(title) or len(title) > 100 or "{" in title or "}" in title
            or block.get("kind") not in (None, "", "table")):
        raise ValueError("仅支持有固定标题的独立正文表，不自动核对动态标题或并排表")
    if sum(other.get("title") == title and not other.get("ledger_only")
           for _, _, other, _ in all_blocks) != 1:
        raise ValueError("正文章节内外存在同名块，不能确认成品中的表")
    templates = (render.get("content_templates") or {}).get("sections") or {}
    if any(isinstance(item, dict) and item.get("ledger_only")
           and str(item.get("ledger_sheet") or "")[:31].casefold() == pair.sheet.casefold()
           for config in templates.values() if isinstance(config, dict)
           for container in config.get("blocks") or [] if isinstance(container, dict)
           for item in (container.get("blocks") or [] if container.get("type") == "row" else [container])):
        raise ValueError("同名工作表还被块级台账使用，不能确认绑定")
    candidates = list(_sheet_candidates(render, pair.sheet))
    if len(candidates) != 1 or candidates[0][2] != pair.sheet:
        raise ValueError("工作表未配置、名称不完全一致或重名，未猜测绑定")
    ledger_metric, ledger, _ = candidates[0]
    metric = block.get("metric")
    rowset = block.get("rows")
    if not metric or metric != ledger_metric or not isinstance(rowset, str) or not _KEY.fullmatch(rowset) or rowset != ledger.get("rows", "items"):
        raise ValueError("必须选择同一指标和明确的原始结果集")
    if any(block.get(key) or ledger.get(key) for key in _UNSUPPORTED) or ledger.get("table_order"):
        raise ValueError("透视、合并或样本视图等非普通结果需要人工核对")
    body_cols, sheet_cols = block.get("columns") or [], ledger.get("columns") or []
    if not body_cols or not sheet_cols or max(len(body_cols), len(sheet_cols)) > _MAX_COLS:
        raise ValueError("请选择明确列，且列数不能超过自动核对上限")
    body_keys, sheet_keys, body_head, sheet_head = [], [], [], []
    for cols, keys, labels in ((body_cols, body_keys, body_head), (sheet_cols, sheet_keys, sheet_head)):
        for col in cols:
            if not isinstance(col, dict) or not _KEY.fullmatch(str(col.get("key") or "")):
                raise ValueError("自动核对仅支持显式绑定的直接字段")
            key = col["key"]
            label = col.get("label") or key
            if (not _plain(label) or key in keys or label in labels
                    or any(col.get(feature) for feature in _DECORATED)
                    or select_rule(render.get("number_display"), metric, col)[0]
                    or col.get("format", "text") not in _FORMATS):
                raise ValueError("多层、隐藏、样式变换或重名列需要人工核对")
            keys.append(key)
            labels.append(label)
    if not set(body_keys) <= set(sheet_keys):
        raise ValueError("核对工作表必须包含正文表的全部已绑定字段")
    data = _find_metric_result(report, metric)
    if not data or data.get("_error") or any(data.get(flag) for flag in _VARIANTS):
        raise ValueError("指标无稳定结果，或返回了特殊结构，未自动核对")
    rows = data.get(rowset)
    if not isinstance(rows, list) or not rows:
        raise ValueError("结果集缺失或为空；正文可能只有空结果说明")
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError("结果集包含非普通数据行")
    rule = block.get("table_order")
    if rule and (not isinstance(rule, dict) or set(rule) != {"key", "direction"}
                 or not isinstance(rule["key"], str) or not rule["key"].strip()
                 or rule["direction"] not in ("asc", "desc")):
        raise ValueError("正文排序配置不明确，不能自动核对")
    body_source = filter_rows(rows, block["row_filter"]) if "row_filter" in block else rows
    if rule and body_source:
        absent = object()
        key = rule["key"]
        if not any(key in row or path_value(row, key, absent) is not absent for row in body_source):
            raise ValueError("正文排序字段未出现在选定结果中")
    body_source = order_table_rows(body_source, block)
    try:
        body_size = len(body_source) if block.get("limit_unbounded") else int(block.get("limit", 200))
    except (TypeError, ValueError):
        raise ValueError("正文展示行数配置无效") from None
    body_rows = body_source[:body_size] if body_size > 0 else []
    sheet_selection = select_ledger_rows(data, ledger)
    if not sheet_selection.found or sheet_selection.source != rowset:
        raise ValueError("台账实际选择的不是已绑定的原始结果集")
    sheet_rows = sheet_selection.rows
    if not body_rows or not sheet_rows or max(len(body_rows), len(sheet_rows)) > _MAX_ROWS:
        raise ValueError("筛选后的范围为空、无效，或超过自动核对上限")
    # Both projections preserve row-object identity from the same frozen result list.
    # Compare multiplicity too; two equal-looking rows must not replace each other.
    uncovered = Counter(map(id, body_rows)) - Counter(map(id, sheet_rows))
    if uncovered:
        raise ValueError("台账的筛选或行数范围未覆盖正文实际选择的源记录")
    body_expected, sheet_expected = [], []
    for row in body_rows:
        if any(key not in row or not _scalar(row[key]) for key in body_keys):
            raise ValueError("正文字段缺失或包含不支持的值")
        if any(type(row[col["key"]]) is int and abs(row[col["key"]]) >= 10**15
               and col.get("format", "text") != "text" for col in body_cols):
            raise ValueError("长整数在正文使用了数值格式，无法保证原值精度")
        body_expected.append([_format(row[col["key"]], str(col.get("format", "text"))) for col in body_cols])
    for row in sheet_rows:
        if any(key not in row or not _scalar(row[key]) for key in sheet_keys):
            raise ValueError("台账字段缺失或包含不支持的值")
        stored = [excel_value(row[key]) for key in sheet_keys]
        sheet_expected.append([None if value == "" else value for value in stored])
    return body_head, body_expected, sheet_head, sheet_expected


def _text_content(token) -> str:
    return "".join(child.content for child in token.children or [] if child.type in ("text", "code_inline")).strip()


def _markdown(path: Path):
    from markdown_it import MarkdownIt

    tokens = MarkdownIt("commonmark").enable("table").parse(path.read_text(encoding="utf-8"))
    tables = []
    for i, token in enumerate(tokens):
        if token.type != "table_open" or i < 3 or tokens[i - 3].type != "paragraph_open":
            continue
        caption = _text_content(tokens[i - 2])
        table = []
        for part in tokens[i + 1:]:
            if part.type == "table_close":
                break
            if part.type == "tr_open":
                table.append([])
            elif part.type == "inline" and table:
                table[-1].append(_text_content(part))
        tables.append((caption, table))
    return tables


def _html(path: Path):
    from lxml import html

    root = html.fromstring(path.read_bytes())
    tables = []
    for element in root.xpath("//table"):
        prev = element.getprevious()
        if prev is None or prev.tag != "p":
            continue
        content = [[cell.text_content().strip() for cell in row.xpath("./th|./td")]
                   for row in element.xpath("./thead/tr|./tbody/tr|./tr")]
        tables.append((prev.text_content().strip(), content))
    return tables


def _word(path: Path):
    from docx import Document
    from docx.oxml.ns import qn

    tables = []
    for table in Document(path).tables:
        labels = table._tbl.tblPr.findall(qn("w:tblCaption"))
        if len(labels) != 1:
            continue
        caption = labels[0].get(qn("w:val"), "").strip()
        rows = list(table.rows)
        if rows:
            cells = rows[0].cells
            if (len(cells) > 1 and all(cell._tc is cells[0]._tc for cell in cells)
                    and cells[0].text.strip().split("\n", 1)[0] == caption):
                rows = rows[1:]  # Word's repeated caption is not a data/header row.
        tables.append((caption, [[cell.text.strip() for cell in row.cells] for row in rows]))
    return tables


def _xlsx(path: Path, expected_sheet: str):
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=False)
    try:
        if expected_sheet not in book.sheetnames:
            return None
        sheet = book[expected_sheet]
        if (sheet.max_row or 0) > _MAX_ROWS + 1 or (sheet.max_column or 0) > _MAX_COLS:
            raise ValueError("实际工作表超出自动回读限制")
        return [[cell.value for cell in row] for row in islice(sheet.iter_rows(), _MAX_ROWS + 2)]
    finally:
        book.close()


def _numbers_match(a, b) -> bool:
    if type(a) in (int, float) and type(b) in (int, float):
        return a == b if isinstance(a, int) and isinstance(b, int) else math.isclose(a, b, rel_tol=1e-14, abs_tol=0.0)
    return type(a) is type(b) and a == b


def _first_difference(actual, header: list, rows: list, *, raw=False) -> str:
    if actual is None:
        return "实际成品中找不到绑定的表或工作表"
    if not actual or actual[0] != header:
        return "回读表头与配置列不一致"
    if len(actual) - 1 != len(rows):
        return "回读行数与该成品的配置范围不一致"
    equal = _numbers_match if raw else lambda a, b: a == b
    for i, (got, expected) in enumerate(zip(actual[1:], rows), 1):
        if len(got) != len(expected):
            return f"第 {i} 个数据行的列数不同"
        for j, (a, b) in enumerate(zip(got, expected), 1):
            if not equal(a, b):
                return f"第 {i} 个数据行、第 {j} 列的回读值或类型不同"
    return ""


@dataclass
class ExpectedTable:
    pair: Pair
    body_head: list
    body_rows: list
    sheet_head: list
    sheet_rows: list
    targets: list[tuple[str, str]]


@dataclass
class ArtifactReadback:
    caption_prefix: re.Pattern
    tables: list[ExpectedTable]
    checks: list[dict]


def prepare_artifacts(profile: dict, spec, report: dict) -> ArtifactReadback:
    """Capture expectations from the analyzed results before a writer runs."""
    render = profile.get("render") or {}
    prefix = str(((render.get("docx") or {}).get("numbering") or {}).get("table_prefix") or "表")
    caption_prefix = re.compile(r"^" + re.escape(prefix) + r" \d+(?:-\d+)? ")
    blocks = list(_section_blocks(profile, spec))
    pairs = [Pair(section, chapter.id, dict(block), str(block["verify_with_ledger"]).strip(), nested)
             for chapter, section, block, nested in blocks
             if block.get("type", "table") == "table" and not block.get("ledger_only")
             and isinstance(block.get("verify_with_ledger"), str) and block["verify_with_ledger"].strip()]
    checks = []
    tables = []
    formats = (("markdown", spec.markdown_outputs), ("html", spec.html_outputs), ("docx", spec.docx_outputs))
    for pair in pairs[:_MAX_PAIRS]:
        try:
            body_head, body_rows, sheet_head, sheet_rows = _prepare(pair, profile, report, blocks)
        except ValueError as exc:
            checks.append(pair.receipt("binding", "manual", str(exc)))
            continue
        targets = [(fmt, item.key) for fmt, items in formats for item in items
                   if not item.chapter_id or item.chapter_id == pair.chapter]
        if not targets:
            checks.append(pair.receipt("binding", "manual", "此小节没有配置正文成品，未做跨产物核对"))
            continue
        tables.append(ExpectedTable(pair, body_head, body_rows, sheet_head, sheet_rows, targets))
    if len(pairs) > _MAX_PAIRS:
        checks.append(pairs[_MAX_PAIRS].receipt("binding", "manual", "超过本次自动核对的表格上限，其余未核对"))
    return ArtifactReadback(caption_prefix, tables, checks)


def read_artifacts(plan: ArtifactReadback, outputs: dict[str, dict[str, Path]]) -> list[dict]:
    """Read actual export contents, but only return the comparisons and locations."""
    checks = list(plan.checks)
    cache: dict[tuple[str, Path], list] = {}
    parsers = {"markdown": _markdown, "html": _html, "docx": _word}

    def read(pair, fmt, path, expected_head, expected_rows, parser=None):
        if path is None or not path.is_file():
            return pair.receipt(fmt, "mismatch", "未找到已配置的成品文件")
        try:
            if path.stat().st_size > _MAX_BYTES:
                return pair.receipt(fmt, "manual", "成品超出自动回读大小上限", path=path)
            if fmt == "xlsx":
                actual = _xlsx(path, pair.sheet)
            else:
                store_key = (fmt, path)
                if store_key not in cache:
                    cache[store_key] = parser(path)
                title = str(pair.block["title"])
                candidates = [(plan.caption_prefix.sub("", caption), table) for caption, table in cache[store_key]]
                if fmt == "docx" and any(_CONTINUATION.search(caption) and _CONTINUATION.sub("", caption) == title
                                         for caption, _ in candidates):
                    return pair.receipt(fmt, "manual", "实际 Word 使用多段续表，尚不自动合并回读", path=path)
                matches = [table for caption, table in cache[store_key]
                           if caption == title or plan.caption_prefix.sub("", caption) == title]
                if len(matches) > 1:
                    return pair.receipt(fmt, "manual", "实际成品中有多个同名表，无法唯一匹配", path=path)
                actual = matches[0] if matches else None
            problem = _first_difference(actual, expected_head, expected_rows, raw=fmt == "xlsx")
            return pair.receipt(fmt, "mismatch" if problem else "verified",
                                problem or "回读与同一指标的配置范围一致", path=path, rows=len(expected_rows))
        except Exception:  # File format errors cannot prevent the other files from being delivered.
            return pair.receipt(fmt, "manual", "无法可靠回读该成品，文件仍可下载", path=path)

    for item in plan.tables:
        for fmt, key in item.targets:
            checks.append(read(item.pair, fmt, outputs.get(fmt, {}).get(key), item.body_head, item.body_rows, parsers[fmt]))
        checks.append(read(item.pair, "xlsx", outputs.get("ledger", {}).get("ledger"), item.sheet_head, item.sheet_rows))
    return checks
