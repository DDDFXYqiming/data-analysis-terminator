"""Read back published chart labels and numbers, not the raster image."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from terminator.render.renderers_core import _find_metric_result

_MAX_CHARTS = 24
_MAX_POINTS = 80
_KEY = re.compile(r"[A-Za-z_][\w-]*", re.ASCII)
_LITERAL = re.compile(r"[^<>&|*_\\`\[\]{}\r\n]+")
_NUMBER = re.compile(r"-?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?", re.I)
_TYPES = {"bar", "line", "area"}


@dataclass
class PublishedChart:
    section: Any
    title: str
    points: list[tuple[str, Decimal]]
    targets: list[tuple[str, str]]

    def receipt(self, fmt, status, reason, *, path=None, rows=0):
        return {
            "sectionId": str(self.section.id)[:140], "sectionTitle": str(self.section.title)[:240],
            "kind": "chart", "table": self.title[:140], "sheet": "", "format": fmt,
            "file": path.name[:200] if path else "", "status": status, "rows": rows, "reason": reason,
        }


def _literal(value, length):
    return isinstance(value, str) and 0 < len(value) <= length and value == value.strip() and bool(_LITERAL.fullmatch(value))


def _field(value):
    return isinstance(value, str) and _KEY.fullmatch(value)


def _freeze(block, report, content):
    kind = block.get("chart_type", "bar")
    options = block.get("chart_options") or {}
    defaults = (content.get("chart_defaults") or {}).get(kind, {}) if isinstance(kind, str) else {}
    if (not isinstance(kind, str) or kind not in _TYPES or not isinstance(options, dict)
            or any(option != "color" for option in options)
            or not isinstance(defaults, dict) or any(option != "color" for option in defaults)
            or any(block.get(key) for key in ("group", "row_key", "col_key", "unit", "xlabel", "ylabel",
                                              "chart_axes", "chart_annotation"))):
        raise ValueError("当前只自动核对没有分组、换算、排序或标记的普通单系列柱图、折线图和面积图")
    metric, rowset = block.get("metric"), block.get("rows")
    label, value = block.get("label"), block.get("value")
    if (not isinstance(metric, str) or not re.fullmatch(r"[\w.-]+", metric)
            or not all(map(_field, (rowset, label, value))) or label == value or value == "share_pct"):
        raise ValueError("需要明确选择结果集、标签字段和一个原始数值字段")
    data = _find_metric_result(report, metric)
    source = data.get(rowset)
    limit = block.get("limit", "")
    if limit not in (None, "") and not re.fullmatch(r"[0-9]{1,8}", str(limit)):
        raise ValueError("图表展示范围无效")
    limit = int(limit) if limit not in (None, "") else 0
    if data.get("_error") or not isinstance(source, list) or not source:
        raise ValueError("绑定结果集缺失或没有可核对的数据点")
    count = min(len(source), limit) if limit else len(source)
    if count > _MAX_POINTS:
        raise ValueError("图表数据点超过自动核对上限")
    points, seen = [], set()
    for row in source[:count]:
        key = row.get(label) if isinstance(row, dict) else None
        number = row.get(value) if isinstance(row, dict) else None
        key = str(key) if type(key) is int else key
        if (not _literal(key, 120) or key in seen
                or type(number) not in (int, float) or abs(number) >= 10**15 or not math.isfinite(number)):
            raise ValueError("存在重复标签、空值或非直接有限数值，未推断图表数据")
        seen.add(key)
        points.append((key, Decimal(str(number))))
    return points


def prepare_charts(render, blocks, formats, report):
    """Freeze the expected projection before any export renderer runs."""
    content = render.get("content_templates") or {}
    charts, checks = [], []
    selected = [(chapter, section, block, nested) for chapter, section, block, nested in blocks
                if block.get("type") == "chart" and not block.get("ledger_only")
                and block.get("verify_chart_data") is True]
    titles = [block.get("title") for _, _, block, _ in blocks if not block.get("ledger_only")]
    for chapter, section, block, nested in selected[:_MAX_CHARTS + 1]:
        title = block.get("title")
        chart = PublishedChart(section, str(title or "未命名图表"), [], [])
        if len(charts) + len(checks) == _MAX_CHARTS:
            checks.append(chart.receipt("binding", "manual", "超过本次图表核对上限，其余未核对"))
            break
        try:
            if nested or not _literal(title, 100) or titles.count(title) != 1:
                raise ValueError("需要唯一固定图题；并排、动态或同名图表不能可靠定位")
            chart.points = _freeze(block, report, content)
            chart.targets = [(fmt, item.key) for fmt, items in formats for item in items
                             if not item.chapter_id or item.chapter_id == chapter.id]
            if not chart.targets:
                raise ValueError("此小节没有配置可核对的正文成品")
        except ValueError as exc:
            checks.append(chart.receipt("binding", "manual", str(exc)))
        else:
            charts.append(chart)
    return charts, checks


def html_chart_data(path: Path):
    from lxml import html

    root = html.fromstring(path.read_bytes())
    plots = []
    for figure in root.xpath("//figure[contains(concat(' ', normalize-space(@class), ' '), ' chart-card ')]"):
        images = figure.xpath("./img")
        if len(images) != 1:
            continue
        caption = images[0].get("alt", "")
        # The actual reader-facing series, not the PNG or hidden attributes.
        lists = figure.xpath("./figcaption/details[summary[normalize-space(.)='查看图中数据']]/ul")
        rows = None
        if len(lists) == 1:
            rows = [[part.text_content().strip() for part in item.xpath("./*")]
                    for item in lists[0].xpath("./li")]
        plots.append((caption, rows))
    return plots


def chart_difference(actual, expected, fmt):
    if len(actual) != len(expected):
        return "可读数据点数与配置范围不一致"
    for index, (cells, (label, value)) in enumerate(zip(actual, expected), 1):
        size = 3 if fmt == "markdown" else 2
        if len(cells) != size or cells[0] != label:
            return f"第 {index} 个可读数据点的标签或顺序不同"
        number = cells[1]
        # Restrict decimal syntax before parsing and compare values exactly.
        if len(number) > 48 or not _NUMBER.fullmatch(number) or Decimal(number.replace(",", "")) != value:
            return f"第 {index} 个可读数据点的数值不同"
    return ""


def read_chart(chart, fmt, path, prefix, cache, markdown_reader, markdown_brief, max_bytes):
    if path is None or not path.is_file():
        return chart.receipt(fmt, "mismatch", "未找到已配置的成品文件")
    if fmt == "docx":
        return chart.receipt(fmt, "manual", "此轮只查可读数据，未核对 Word 图像", path=path)
    if fmt == "markdown" and markdown_brief:
        return chart.receipt(fmt, "manual", "Markdown 简报没有独立数据表，本次未核对", path=path)
    try:
        if path.stat().st_size > max_bytes:
            return chart.receipt(fmt, "manual", "成品超出自动回读大小上限", path=path)
        key = ("html-chart" if fmt == "html" else fmt, path)
        if key not in cache:
            cache[key] = (html_chart_data if fmt == "html" else markdown_reader)(path)
        matches = [rows for caption, rows in cache[key] if caption == chart.title
                   or (fmt == "markdown" and prefix.sub("", caption) == chart.title)]
        if len(matches) > 1:
            return chart.receipt(fmt, "manual", "实际成品中有多个同名图表或表，不能唯一定位", path=path)
        if not matches or matches[0] is None:
            return chart.receipt(fmt, "mismatch", "在实际成品中未找到绑定图表的独立可读数据", path=path)
        actual = matches[0]
        if fmt == "markdown":
            if not actual or actual[0] != ["项目", "数值", "相对规模（绝对值）"]:
                return chart.receipt(fmt, "mismatch", "图表的可读数据表头不同", path=path)
            actual = actual[1:]
        problem = chart_difference(actual, chart.points, fmt)
        return chart.receipt(fmt, "mismatch" if problem else "verified",
                             problem or "可读标签和数值相符；不核对图形外观", path=path, rows=len(chart.points))
    except Exception:  # An unreadable format must not suppress other checks or downloads.
        return chart.receipt(fmt, "manual", "无法可靠回读该成品，文件仍可下载", path=path)
