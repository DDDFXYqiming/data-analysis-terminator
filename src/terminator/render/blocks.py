from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any, Union

from terminator.render.table_merge import parse_merges
from terminator.render.table_rows import split_table_row
from terminator.render.word_pagination import Controls, Placement, Point, is_marker, strip_markers

ALIGN_LEFT = "l"
ALIGN_CENTER = "c"
ALIGN_RIGHT = "r"


@dataclass(frozen=True, kw_only=True)
class Block:
    word_placement: Placement | None = None


@dataclass(frozen=True)
class Heading(Block):
    text: str
    level: int = 2


@dataclass(frozen=True)
class Paragraph(Block):
    text: str
    lead: str = ""
    size: float | None = None
    align: str = ALIGN_LEFT
    inline_emphasis: bool = False


@dataclass(frozen=True)
class BulletList(Block):
    items: tuple[str, ...] = ()


@dataclass(frozen=True)
class Table(Block):
    headers: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    align: tuple[str, ...] = ()
    widths: tuple[float, ...] = ()
    caption: str = ""
    note: str = ""
    caption_center: bool = False
    merges: tuple[tuple[tuple[int, int], ...], ...] = ()
    lock_widths: tuple[float | None, ...] = ()
    groups: tuple[str, ...] = ()
    repeat_headers: bool | None = None
    keep_next: tuple[int, ...] = ()
    display_links: tuple[tuple[Any, ...], ...] = ()
    display_alerts: tuple[tuple[Any, ...], ...] = ()
    word_note: Point | None = None


@dataclass(frozen=True)
class Figure(Block):
    image_path: str
    caption: str = ""
    width_cm: float = 15.5
    image_bytes: bytes | None = None
    description: str = ""
    caption_block: Paragraph | None = None


@dataclass(frozen=True)
class Callout(Block):
    text: str
    title: str = ""
    kind: str = "info"


@dataclass(frozen=True)
class PageBreak(Block):
    pass


@dataclass(frozen=True)
class ChartPlaceholder(Block):
    text: str = ""


@dataclass(frozen=True)
class RawMarkdown(Block):
    text: str = ""


@dataclass(frozen=True)
class BlockRow(Block):
    columns: tuple[tuple["Block", ...], ...] = ()
    ratios: tuple[float, ...] = ()
    paper_widths: tuple[float, ...] = ()


AnyBlock = Union[
    Heading, Paragraph, BulletList, Table, Figure, Callout, PageBreak, ChartPlaceholder, RawMarkdown, BlockRow
]

_ALIGN_MD = {ALIGN_LEFT: "---", ALIGN_CENTER: ":---:", ALIGN_RIGHT: "---:"}

def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", "<br>")

def to_markdown(blocks: list[Block]) -> str:
    out: list[str] = []
    for block in blocks:
        if isinstance(block, BlockRow):
            for column in block.columns:
                out.extend(to_markdown(list(column)).rstrip().split("\n\n"))
        elif isinstance(block, RawMarkdown):
            out.append(block.text)
        elif isinstance(block, Heading):
            prefix = "#" * max(1, min(int(block.level), 6))
            out.append("%s %s" % (prefix, block.text))
        elif isinstance(block, Paragraph):
            text = block.text
            if block.lead:
                text = "**%s**%s" % (block.lead, text)
            out.append(text)
        elif isinstance(block, BulletList):
            out.append("\n".join("- %s" % item for item in block.items))
        elif isinstance(block, Table):
            out.append(_table_md(block))
        elif isinstance(block, Figure):
            out.append("![%s](%s)" % (block.caption or "", block.image_path))
        elif isinstance(block, Callout):
            title = ("**%s** " % block.title) if block.title else ""
            out.append("> %s%s" % (title, block.text))
        elif isinstance(block, ChartPlaceholder):
            out.append(block.text)
        elif isinstance(block, PageBreak):
            out.append("\n---\n")
    return "\n\n".join(x for x in out if x is not None) + "\n"

def _table_md(block: Table) -> str:
    if not block.headers:
        return ""
    cols = len(block.headers)
    aligns = list(block.align) + [ALIGN_LEFT] * (cols - len(block.align))
    lines = ["| " + " | ".join(_md_cell(h) for h in block.headers) + " |"]
    lines.append("| " + " | ".join(_ALIGN_MD.get(a, "---") for a in aligns) + " |")
    for row in block.rows:
        cells = [_md_cell(c) for c in row]
        if len(cells) < cols:
            cells += [""] * (cols - len(cells))
        lines.append("| " + " | ".join(cells[:cols]) + " |")
    if block.note:
        lines.append("")
        lines.append("_%s_" % block.note)
    return "\n".join(lines)

_ALIGN_CSS = {ALIGN_LEFT: "left", ALIGN_CENTER: "center", ALIGN_RIGHT: "right"}

def to_html(blocks: list[Block]) -> str:
    import html as _html

    out: list[str] = []
    for block in blocks:
        if isinstance(block, BlockRow):
            ratios = block.ratios or tuple(1.0 for _ in block.columns)
            ratios = tuple(max(0.1, float(value)) for value in ratios[: len(block.columns)])
            if len(ratios) < len(block.columns):
                ratios += tuple(1.0 for _ in block.columns[len(ratios):])
            columns = " ".join("%gfr" % value for value in ratios)
            cells = "".join(
                '<div class="block-row-cell">%s</div>' % to_html(list(column))
                for column in block.columns
            )
            out.append('<div class="block-row" style="grid-template-columns:%s">%s</div>' % (columns, cells))
        elif isinstance(block, RawMarkdown):
            out.append(block.text)
        elif isinstance(block, Heading):
            tag = "h%d" % max(1, min(int(block.level), 6))
            out.append("<%s>%s</%s>" % (tag, _html.escape(block.text), tag))
        elif isinstance(block, Paragraph):
            lead = ("<strong>%s</strong>" % _html.escape(block.lead)) if block.lead else ""
            out.append('<p style="text-align:%s">%s%s</p>' % (_ALIGN_CSS.get(block.align, "left"), lead, _html.escape(block.text)))
        elif isinstance(block, BulletList):
            items = "".join("<li>%s</li>" % _html.escape(i) for i in block.items)
            out.append("<ul>%s</ul>" % items)
        elif isinstance(block, Table):
            out.append(_table_html(block, _html))
        elif isinstance(block, Figure):
            out.append('<figure><img src="%s"/><figcaption>%s</figcaption></figure>' % (_html.escape(block.image_path), _html.escape(block.caption)))
        elif isinstance(block, Callout):
            out.append('<div class="callout callout-%s"><strong>%s</strong>%s</div>' % (block.kind, _html.escape(block.title), _html.escape(block.text)))
        elif isinstance(block, ChartPlaceholder):
            out.append('<div class="chart-placeholder">%s</div>' % _html.escape(block.text))
        elif isinstance(block, PageBreak):
            out.append('<hr/>')
    return "\n".join(out)

def _table_html(block: Table, _html: Any) -> str:
    if not block.headers:
        return ""
    cols = len(block.headers)
    aligns = list(block.align) + [ALIGN_LEFT] * (cols - len(block.align))
    head = "".join(
        '<th style="text-align:%s">%s</th>' % (_ALIGN_CSS.get(aligns[i], "left"), _html.escape(str(h)))
        for i, h in enumerate(block.headers)
    )
    body = []
    for row in block.rows:
        cells = list(row) + [""] * (cols - len(row))
        body.append(
            "<tr>"
            + "".join(
                '<td style="text-align:%s">%s</td>' % (_ALIGN_CSS.get(aligns[i], "left"), _html.escape(str(c)))
                for i, c in enumerate(cells[:cols])
            )
            + "</tr>"
        )
    note = ('<p class="table-note">%s</p>' % _html.escape(block.note).replace("\n", "<br/>")
            if block.note else "")
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>%s" % (head, "".join(body), note)

def table_styles(styles: dict, field: str, rows: int, columns: int) -> tuple[tuple[Any, ...], ...]:
    items = styles.get(field)
    if not isinstance(items, list):
        return ()
    return tuple(tuple(x[:columns]) if isinstance(x, list) else () for x in items[:rows])


def markdown_to_blocks(text: str, *, word_controls: Controls | None = None) -> list[Block]:
    blocks: list[Block] = []
    pending_styles: dict[str, Any] = {}
    placement = None
    lines = (text or "").splitlines()
    if word_controls is not None:
        lines = [line if is_marker(line.strip()) else strip_markers(line) for line in lines]
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()
        if not stripped:
            i += 1
            continue

        if word_controls is not None and is_marker(stripped):
            if (registered := word_controls.read(stripped)) is not None:
                placement = registered
            i += 1
            continue
        # An override is for the next matching real object only. Nonmatching
        # text never carries it forward into another object or section.
        incoming = None
        table_metadata = stripped.startswith("[表格展示] ") and i + 2 < len(lines) and (
            lines[i + 1].strip().startswith("|") and _is_sep_row(lines[i + 2])
        )
        if not table_metadata:
            incoming, placement = placement, None

        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            blocks.append(Heading(text=stripped[level:].strip(), level=level,
                                  word_placement=incoming if incoming and incoming.target == "paragraph" else None))
            i += 1
            continue

        if stripped.startswith("!["):
            from .raster_evidence import parse_image

            image = parse_image(stripped)
            if image:
                caption, uri, data = image
                blocks.append(Figure(image_path=uri, caption=caption, image_bytes=data))
                i += 1
                continue

        if stripped.startswith("[图表]") or stripped.startswith("[卡片]"):
            blocks.append(ChartPlaceholder(text=stripped,
                                           word_placement=incoming if incoming and incoming.target == "figure" else None))
            i += 1
            continue

        if stripped in ("---", "***", "___"):
            blocks.append(PageBreak())
            i += 1
            continue

        if stripped.startswith("<small"):
            notes = []
            while i < len(lines) and lines[i].strip().startswith("<small"):
                note_text = _strip_tags(lines[i].strip())
                if note_text:
                    notes.append(note_text)
                i += 1
            notes_text = "\n".join(notes)
            note = incoming if incoming and incoming.target == "note" else None
            last = blocks[-1] if blocks and isinstance(blocks[-1], Table) else None
            if last is not None and notes_text:
                same_table = (not note or note.table_owner is None or
                              (last.word_placement and last.word_placement.table_owner is note.table_owner))
                # Keep the legacy note attachment, but never transfer an opted-in
                # note's controls to an unrelated preceding table.
                if not same_table:
                    blocks.append(Paragraph(text=notes_text, size=8.5, word_placement=note))
                    continue
                blocks[-1] = replace(last, note="\n".join(filter(None, (last.note, notes_text))),
                                     word_note=note.point if note else last.word_note)
            elif notes_text:
                blocks.append(Paragraph(text=notes_text, size=8.5, word_placement=note))
            continue

        if table_metadata:
            # #324/#329：合并区段与列宽锁定的样式指令；Word 侧消费后附到下一张表。
            try:
                raw = json.loads(stripped[len("[表格展示] "):])
            except (ValueError, RecursionError):
                raw = {}
            pending_styles = raw if isinstance(raw, dict) else {}
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and _is_sep_row(lines[i + 1]):
            table, i = _parse_table(lines, i)
            if table:
                if pending_styles:
                    keep = pending_styles.get("keep_next")
                    merges = pending_styles.get("merges")
                    widths = pending_styles.get("widths")
                    table = replace(
                        table,
                        caption=_strip_tags(pending_styles["caption"]) if isinstance(pending_styles.get("caption"), str) else "",
                        caption_center=pending_styles.get("caption_center") is True,
                        merges=parse_merges(merges, len(table.rows), len(table.headers)),
                        keep_next=tuple(i for i in keep if type(i) is int and 0 <= i < len(table.rows)-1)
                        if isinstance(keep, list) else (),
                        groups=header_groups(pending_styles, len(table.headers)),
                        repeat_headers=pending_styles.get("repeat_headers"),
                        display_links=table_styles(pending_styles, "display_links", len(table.rows), len(table.headers)),
                        display_alerts=table_styles(pending_styles, "display_alerts", len(table.rows), len(table.headers)),
                        lock_widths=tuple(
                            float(w) if isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0 else None
                            for w in (widths if isinstance(widths, list) else [])
                        ),
                    )
                    pending_styles = {}
                if incoming and incoming.target == "table":
                    table = replace(table, word_placement=incoming)
                blocks.append(table)
            continue

        if stripped.startswith("- "):
            items = []
            while i < len(lines) and lines[i].strip().startswith("- "):
                items.append(lines[i].strip()[2:].strip())
                i += 1
            blocks.append(BulletList(items=tuple(items)))
            continue

        if stripped.startswith(">"):
            body = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                body.append(lines[i].strip().lstrip(">").strip())
                i += 1
            blocks.append(Callout(text=" ".join(body)))
            continue

        from .raster_evidence import INLINE_MARKER

        emphasis = stripped.endswith(INLINE_MARKER)
        lead, body = _split_lead(stripped.removesuffix(INLINE_MARKER))
        blocks.append(Paragraph(text=_strip_tags(_unitalic(body)), lead=_strip_tags(lead), inline_emphasis=emphasis,
                                word_placement=incoming if incoming and incoming.target == "paragraph" else None))
        i += 1
    return _group_row_markers(blocks)

def _group_row_markers(blocks: list[Block]) -> list[Block]:
    out: list[Block] = []
    columns: list[list[Block]] | None = None
    ratios: tuple[float, ...] = ()
    for block in blocks:
        marker = block.text.strip() if isinstance(block, (Paragraph, RawMarkdown)) else ""
        if marker.startswith("[并排开始]"):
            columns = None
            ratios = ()
            for part in marker.replace("[并排开始]", "", 1).strip().split("|"):
                try:
                    ratios += (max(0.1, float(part)),)
                except (TypeError, ValueError):
                    ratios += (1.0,)
            continue
        if marker == "[并排列]" and columns is not None:
            columns.append([])
            continue
        if marker == "[并排列]" and columns is None:
            columns = [[]]
            continue
        if marker == "[并排结束]" and columns is not None:
            out.append(BlockRow(columns=tuple(tuple(items) for items in columns), ratios=ratios))
            columns = None
            ratios = ()
            continue
        if columns is not None:
            columns[-1].append(block)
        else:
            out.append(block)
    if columns is not None:
        out.append(BlockRow(columns=tuple(tuple(items) for items in columns), ratios=ratios))
    return out

def _is_sep_row(line: str) -> bool:
    raw = line.strip()
    if not raw.startswith("|"):
        return False
    return set(raw.replace("|", "").replace(" ", "")) <= set("-:") and "-" in raw

def _unitalic(text: str) -> str:
    if len(text) > 1 and text.startswith("_") and text.endswith("_"):
        return text[1:-1]
    return text

def _parse_table(lines: list[str], start: int) -> tuple[Table | None, int]:
    header_cells = _split_row(lines[start])
    sep_cells = _split_row(lines[start + 1])
    aligns: list[str] = []
    for sep in sep_cells:
        sep = sep.strip()
        if sep.endswith(":") and sep.startswith(":"):
            aligns.append(ALIGN_CENTER)
        elif sep.endswith(":"):
            aligns.append(ALIGN_RIGHT)
        else:
            aligns.append(ALIGN_LEFT)
    rows: list[tuple[Any, ...]] = []
    buffer: list[str] = []
    i = start + 2
    while i < len(lines):
        raw = lines[i]
        cur = raw.strip()
        if cur.startswith("|"):
            if buffer:
                rows.append(tuple(_split_row(" ".join(buffer))))
            buffer = [cur]
            i += 1
            continue
        if not cur or cur.startswith("#") or cur.startswith("[图表]") or cur.startswith("[卡片]") or cur.startswith("[并排"):
            break
        if cur.startswith("<small"):
            break
        if buffer:
            buffer.append(cur)
        i += 1
    if buffer:
        rows.append(tuple(_split_row(" ".join(buffer))))
    return (
        Table(
            headers=tuple(header_cells),
            rows=tuple(rows),
            align=tuple(aligns),
        ),
        i,
    )

def _split_row(line: str) -> list[str]:
    return [cell.replace("<br>", "\n") for cell in split_table_row(line)]

def _split_lead(text: str) -> tuple[str, str]:
    if text.startswith("**"):
        end = text.find("**", 2)
        if end > 0:
            return text[2:end], text[end + 2 :]
    return "", text

def _strip_tags(text: str) -> str:
    import re

    cleaned = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
    return cleaned.replace("&nbsp;", " ").strip()


@dataclass
class BlockList(list):
    _items: list[Block] = field(default_factory=list)

    def add(self, block: Block) -> "BlockList":
        self.append(block)
        return self


def header_groups(styles, count):
    values = (styles or {}).get("groups")
    if isinstance(values, list) and len(values) == count and all(isinstance(v, str) for v in values) and any(values):
        return tuple(values)
    return ()


def header_runs(groups):
    start = 0
    while start < len(groups):
        end = start + 1
        while end < len(groups) and groups[start] and groups[end] == groups[start]:
            end += 1
        yield start, end, groups[start]
        start = end
