"""Bound local Word layout to real render objects, never to authored marker text."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import secrets
import unicodedata

_MARK = re.compile(r"\ue070DATW_[0-9a-f]{24}_[0-9]+\ue071")
_FLAGS = ("page_before", "keep_next", "keep_lines")
_SLOTS = {
    "text": {"body"}, "template": {"body"}, "scope": {"body"},
    "table": {"caption", "note", "data_rows"}, "chart": {"caption", "note", "figure_group"},
}
FIGURE_GROUP_TYPES = {"heat", "bar", "barh", "line"}


@dataclass(frozen=True)
class Point:
    page_before: bool | None = None
    keep_next: bool | None = None
    keep_lines: bool | None = None


@dataclass(frozen=True)
class Placement:
    target: str
    point: Point | None = None
    data_rows: str | None = None
    caption_above: bool = False
    table_owner: object | None = None
    figure_group: bool = False
    figure_lead: str = ""
    figure_note: str = ""
    figure_range: str = ""
    figure_width: float | None = None
    figure_continued: bool = False


def chart_text_height(paper, *texts):
    """Conservative print height in centimeters, including wrapping and spacing."""
    capacity = max(1, (paper.width * 28.35 - 12) / max(paper.font, 1))
    total = 0.
    for text in texts:
        if not text:
            continue
        for line in str(text).splitlines():
            units = sum(1.08 if unicodedata.east_asian_width(c) in "FWA" else .61 for c in line)
            total += max(1, math.ceil(units / capacity)) * paper.line_pt + paper.before_pt + paper.after_pt
    return total / 28.35


def policies(block: dict) -> dict:
    raw = block.get("word_pagination")
    if raw is None:
        return {}
    allowed = _SLOTS.get(block.get("type", "table"), set())
    if not isinstance(raw, dict) or set(raw) - allowed:
        raise ValueError("该内容块不支持所选的 Word 局部分页位置")
    selected = {}
    for slot, option in raw.items():
        if slot == "figure_group":
            if type(option) is not bool:
                raise ValueError("Word 图文同页必须明确设置为开或关")
            kind = block.get("chart_type", "bar")
            if not isinstance(kind, str) or kind not in FIGURE_GROUP_TYPES:
                raise ValueError("只有标准柱形、折线和矩阵图支持 Word 图文同页")
            if option:
                selected[slot] = True
            continue
        if slot == "data_rows":
            if option not in ("allow", "keep_short"):
                raise ValueError("Word 数据行请选择允许跨页或仅短行尽量不拆")
            selected[slot] = option
            continue
        if (not isinstance(option, dict) or set(option) - set(_FLAGS)
                or any(type(value) is not bool for value in option.values())):
            raise ValueError("Word 局部分页开关必须是明确的开或关")
        if option:
            selected[slot] = Point(**option)
    return selected


class WordPaginationError(ValueError):
    def __init__(self, path: str, block: dict, message: str, *, in_row: bool):
        chart = block.get("type") == "chart"
        title = " ".join(str(block.get("title") or "").split())[:80]
        self.path = path + ".word_pagination"
        self.problem = message
        self.target = ("图块" if chart else "内容块") + (f"「{title}」" if title else "")
        if chart:
            kind = " ".join(str(block.get("chart_type", "bar")).split())[:32]
            self.target += f"（图型 {kind}）"
        alternative = (
            "移除不支持的选项；独立图块可改用「题注与下段同页」（caption.keep_next）"
            if chart else "移除不支持的 Word 分页位置或开关"
        )
        self.fix = "先移除子块分页，或将并排子块拆成独立内容块；" + alternative if in_row else alternative
        super().__init__(f"{self.path}：{self.target}：{message}。{self.fix}")


def pagination_errors(render: dict):
    root = render.get("content_templates")
    sections = root.get("sections") if isinstance(root, dict) else None
    if not isinstance(sections, dict):
        return

    def inspect(block, path, *, in_row=False):
        try:
            selected = policies(block)
            if selected and in_row:
                raise ValueError("并排组不支持 Word 局部分页")
        except (ValueError, TypeError) as exc:
            yield WordPaginationError(path, block, str(exc), in_row=in_row)
        if block.get("type") == "row":
            children = block.get("blocks")
            if isinstance(children, (list, tuple)):
                for index, child in enumerate(children):
                    if isinstance(child, dict):
                        yield from inspect(child, f"{path}.blocks[{index}]", in_row=True)

    for name, section in sections.items():
        blocks = section.get("blocks") if isinstance(section, dict) else None
        if isinstance(blocks, (list, tuple)):
            for index, block in enumerate(blocks):
                if isinstance(block, dict):
                    yield from inspect(block, f"render.content_templates.sections.{name}.blocks[{index}]")


def validate_pagination(render: dict) -> None:
    if error := next(pagination_errors(render), None):
        raise error


class Controls:
    def __init__(self):
        self.prefix = secrets.token_hex(12)
        self.registered = {}

    def add(self, lines, target, point=None, *, data_rows=None, caption_above=False, table_owner=None, **figure):
        if point is not None or data_rows is not None or table_owner is not None or figure:
            key = f"\ue070DATW_{self.prefix}_{len(self.registered)}\ue071"
            self.registered[key] = Placement(target, point, data_rows, caption_above, table_owner, **figure)
            lines.append(key)

    def read(self, marker):
        return self.registered.pop(marker, None)


def is_marker(line: str) -> bool:
    return _MARK.fullmatch(line) is not None


def strip_markers(line: str) -> str:
    return _MARK.sub("", line)


def apply_point(paragraph, point: Point | None):
    if point is None:
        return
    pf = paragraph.paragraph_format
    for key, value in (("page_break_before", point.page_before), ("keep_with_next", point.keep_next),
                       ("keep_together", point.keep_lines)):
        if value is not None:
            setattr(pf, key, value)


def short_row(cells, widths, font_size):
    """Conservative estimate: only comfortably short values can opt out of splitting."""
    for text, width in zip(cells, widths):
        # Treat a wide glyph as a full em, Latin as 0.7em, and reserve cell padding.
        capacity = max(1.0, (28.35 * width - 12) / max(font_size, 1))
        wraps = 0
        for part in str(text).split("\n"):
            units = sum(1.1 if unicodedata.east_asian_width(char) in "FWA" else .72 for char in part)
            wraps += max(1, math.ceil(units / capacity))
            if wraps > 3:
                return False
    return True
