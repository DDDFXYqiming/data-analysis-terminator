from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from terminator.logger import get_logger
from terminator.render.blocks import (
    ALIGN_CENTER,
    ALIGN_RIGHT,
    Block,
    BlockRow,
    BulletList,
    Callout,
    ChartPlaceholder,
    Figure,
    Heading,
    PageBreak,
    Paragraph,
    RawMarkdown,
    Table,
    markdown_to_blocks,
)

logger = get_logger()


@dataclass
class DocxConfig:

    template: str = ""
    page_size: str = "A4"
    margin_cm: tuple[float, float, float, float] = (2.5, 2.5, 2.5, 2.0)
    heading_font_asia: str = "黑体"
    heading_font_latin: str = "Arial"
    heading_size: float = 16.0
    body_font_asia: str = "宋体"
    body_font_latin: str = "Times New Roman"
    body_size: float = 10.5
    line_spacing: float = 1.5
    # 行距用「磅」而不是倍数时填这里；两个都给时磅优先。
    line_spacing_pt: float = 0.0
    # 正文首行缩进几个字（中文报告常用 2）。0 = 不缩进，保持老行为。
    body_first_line_chars: float = 0.0
    table_style: str = "three_line"
    table_font_size: float = 9.0
    table_header_bold: bool = True
    repeat_header_row: bool = True
    header_text: str = ""
    footer_page_number: bool = True
    toc: bool = False
    charts: bool = True
    levels: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_profile(cls, profile: dict[str, Any]) -> "DocxConfig":
        raw = (profile.get("render", {}) or {}).get("docx", {}) or {}
        cfg = cls()
        if not isinstance(raw, dict):
            return cfg
        if raw.get("template"):
            cfg.template = str(raw["template"])
        page = raw.get("page", {}) or {}
        if page.get("size"):
            cfg.page_size = str(page["size"])
        margins = page.get("margin_cm")
        if isinstance(margins, (list, tuple)) and len(margins) == 4:
            cfg.margin_cm = tuple(float(m) for m in margins)
        fonts = raw.get("fonts", {}) or {}
        heading = fonts.get("heading", {}) or {}
        body = fonts.get("body", {}) or {}
        cfg.heading_font_asia = str(heading.get("asiatype", cfg.heading_font_asia))
        cfg.heading_font_latin = str(heading.get("latin", cfg.heading_font_latin))
        cfg.heading_size = float(heading.get("size", cfg.heading_size))
        cfg.body_font_asia = str(body.get("asiatype", cfg.body_font_asia))
        cfg.body_font_latin = str(body.get("latin", cfg.body_font_latin))
        cfg.body_size = float(body.get("size", cfg.body_size))
        cfg.line_spacing = float(body.get("line_spacing", cfg.line_spacing))
        cfg.line_spacing_pt = float(body.get("line_spacing_pt", cfg.line_spacing_pt) or 0)
        cfg.body_first_line_chars = float(body.get("first_line_chars", cfg.body_first_line_chars) or 0)
        levels = fonts.get("levels")
        if isinstance(levels, (list, tuple)):
            parsed: list[dict[str, Any]] = []
            for item in levels:
                if not isinstance(item, dict):
                    continue
                level: dict[str, Any] = {}
                for key in ("asiatype", "latin", "align"):
                    if item.get(key) is not None:
                        level[key] = str(item[key])
                for key in ("size", "space_before_pt", "space_after_pt", "first_line_chars"):
                    if item.get(key) is not None:
                        level[key] = float(item[key])
                # bold 必须显式判 `is not None`：`False` 是有效值（「这一级不加粗」），
                # 用 `or` 或 `if item.get(key)` 都会把它吞掉。
                if item.get("bold") is not None:
                    level["bold"] = bool(item["bold"])
                parsed.append(level)
            cfg.levels = parsed
        table = raw.get("table", {}) or {}
        cfg.table_style = str(table.get("style", cfg.table_style))
        cfg.table_font_size = float(table.get("font_size", cfg.table_font_size))
        cfg.table_header_bold = bool(table.get("header_bold", cfg.table_header_bold))
        cfg.repeat_header_row = bool(table.get("repeat_header_row", cfg.repeat_header_row))
        if raw.get("header_text") is not None:
            cfg.header_text = str(raw.get("header_text") or "")
        footer = raw.get("footer", {}) or {}
        cfg.footer_page_number = bool(footer.get("page_number", cfg.footer_page_number))
        cfg.toc = bool(raw.get("toc", cfg.toc))
        cfg.charts = bool(raw.get("charts", cfg.charts))
        return cfg

def build_document(cfg: DocxConfig, profile_dir: Path | None = None, header_text: str = ""):
    from docx import Document
    from docx.shared import Cm, Pt

    template_path = Path(cfg.template) if cfg.template else None
    if template_path and profile_dir and not template_path.is_absolute():
        template_path = profile_dir / template_path
    if template_path and template_path.exists():
        doc = Document(str(template_path))
        logger.info("docx 模板: %s" % template_path)
    else:
        if template_path:
            logger.warning("docx 模板不存在，回退内置默认样式: %s" % template_path)
        doc = Document()

    section = doc.sections[0]
    width, height = _page_size(cfg.page_size)
    section.page_width = width
    section.page_height = height
    top, bottom, left, right = cfg.margin_cm
    section.top_margin = Cm(top)
    section.bottom_margin = Cm(bottom)
    section.left_margin = Cm(left)
    section.right_margin = Cm(right)

    _apply_styles(doc, cfg)
    _apply_header_footer(doc, cfg, header_text)
    if cfg.toc:
        add_toc(doc)
    return doc

def _page_size(name: str):
    from docx.shared import Cm

    sizes = {"A4": (Cm(21.0), Cm(29.7)), "A3": (Cm(29.7), Cm(42.0))}
    return sizes.get(name.upper(), sizes["A4"])

def _set_style_font(style, asia: str, latin: str, size: float, bold: bool | None = None):
    from docx.oxml.ns import qn
    from docx.shared import Pt

    style.font.name = latin
    style.font.size = Pt(size)
    if bold is not None:
        style.font.bold = bold
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        from docx.oxml import OxmlElement

        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:ascii"), latin)
    rfonts.set(qn("w:hAnsi"), latin)
    rfonts.set(qn("w:eastAsia"), asia)

_ALIGN_BY_NAME = {"left": 0, "center": 1, "right": 2, "justify": 3}


def _set_style_paragraph(style, level: dict[str, Any]) -> None:
    try:
        pf = style.paragraph_format
    except Exception:
        return
    if "space_before_pt" in level:
        from docx.shared import Pt

        pf.space_before = Pt(level["space_before_pt"])
    if "space_after_pt" in level:
        from docx.shared import Pt

        pf.space_after = Pt(level["space_after_pt"])
    align = level.get("align")
    if align and align in _ALIGN_BY_NAME:
        try:
            from docx.enum.text import WD_ALIGN_PARAGRAPH

            pf.alignment = WD_ALIGN_PARAGRAPH(_ALIGN_BY_NAME[align])
        except Exception:
            pass


def _apply_levels(doc, cfg: DocxConfig) -> bool:
    if not cfg.levels:
        return False
    applied = False
    for index, level in enumerate(cfg.levels[:4]):
        style_name = "Heading %d" % (index + 1)
        try:
            style = doc.styles[style_name]
        except KeyError:
            continue
        asia = level.get("asiatype", cfg.heading_font_asia)
        latin = level.get("latin", cfg.heading_font_latin)
        size = float(level.get("size", cfg.heading_size))
        # bold 只在配置显式写了才设：没写就保留 Word 模板的默认（Title/Heading
        # 在默认模板里是加粗的），不要凭空改成 False。
        bold = level.get("bold")
        _set_style_font(style, asia, latin, size, bold if bold is None else bool(bold))
        _set_style_paragraph(style, level)
        # 标题里的中文字体常常被 Word 主题字体盖掉（w:rFonts 的 eastAsiaTheme）。
        # 显式清掉主题字体引用，配置的 asiatype 才真的生效 —— 这是「配置写了
        # 黑体、Word 里却是宋体」那类问题的根因。
        _clear_theme_fonts(style)
        applied = True
    return applied


def _clear_theme_fonts(style) -> None:
    """去掉样式里的主题字体/颜色引用，让显式字体和颜色生效。

    `w:rFonts` 上如果带 `asciiTheme` / `eastAsiaTheme`，Word 会优先用主题字体，
    显式设的 ascii/eastAsia 被忽略。标题的蓝色也是同一种情况（`w:color` 带
    `themeColor`）。
    """
    from docx.oxml.ns import qn

    rpr = style.element.find(qn("w:rPr"))
    if rpr is None:
        return
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is not None:
        for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            if rfonts.get(qn(attr)) is not None:
                del rfonts.attrib[qn(attr)]
    color = rpr.find(qn("w:color"))
    if color is not None and color.get(qn("w:themeColor")) is not None:
        del color.attrib[qn("w:themeColor")]
        color.set(qn("w:val"), "000000")


def _apply_styles(doc, cfg: DocxConfig) -> None:
    _set_style_font(doc.styles["Normal"], cfg.body_font_asia, cfg.body_font_latin, cfg.body_size)
    try:
        normal_pf = doc.styles["Normal"].paragraph_format
        if cfg.line_spacing_pt:
            from docx.shared import Pt

            normal_pf.line_spacing = Pt(cfg.line_spacing_pt)
        else:
            normal_pf.line_spacing = cfg.line_spacing
        normal_pf.space_after = 0
    except Exception:
        pass
    if _apply_levels(doc, cfg):
        return
    for level, size in ((1, cfg.heading_size), (2, cfg.heading_size - 2), (3, cfg.heading_size - 4)):
        try:
            _set_style_font(
                doc.styles["Heading %d" % level],
                cfg.heading_font_asia,
                cfg.heading_font_latin,
                max(size, 9.0),
                bold=True,
            )
        except KeyError:
            continue

def _apply_header_footer(doc, cfg: DocxConfig, header_text: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    text = header_text or cfg.header_text
    if text and text != "{report_title}":
        paragraph = doc.sections[0].header.paragraphs[0]
        paragraph.text = ""
        run = paragraph.add_run(text)
        run.font.size = _pt(cfg.table_font_size)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    if cfg.footer_page_number:
        footer = doc.sections[0].footer
        paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _add_field(paragraph, "PAGE", "1")

def _pt(value: float):
    from docx.shared import Pt

    return Pt(value)

def _add_field(paragraph, instr: str, placeholder: str = "") -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr_el = OxmlElement("w:instrText")
    instr_el.set(qn("xml:space"), "preserve")
    instr_el.text = " %s " % instr
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    text_el = OxmlElement("w:t")
    text_el.text = placeholder
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for el in (begin, instr_el, sep, text_el, end):
        run._r.append(el)

def add_toc(doc) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = r' TOC \o "1-2" \h \z \u '
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    placeholder = OxmlElement("w:t")
    placeholder.text = ""
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for el in (begin, instr, sep, placeholder, end):
        run._r.append(el)
    doc.add_paragraph()

    settings = doc.settings.element
    update = OxmlElement("w:updateFields")
    update.set(qn("w:val"), "true")
    settings.append(update)

def render_blocks(doc, blocks: list[Block], cfg: DocxConfig, image_dir: Path | None = None) -> None:
    for block in blocks:
        if isinstance(block, BlockRow):
            _write_block_row(doc, block, cfg, image_dir)
        elif isinstance(block, RawMarkdown):
            logger.warning("docx sink 收到未迁移的 RawMarkdown，走 markdown_to_blocks 兜底")
            render_blocks(doc, markdown_to_blocks(block.text), cfg, image_dir)
        elif isinstance(block, Heading):
            _write_heading(doc, block, cfg)
        elif isinstance(block, Paragraph):
            _write_paragraph(doc, block, cfg)
        elif isinstance(block, BulletList):
            for item in block.items:
                doc.add_paragraph(_plain(item), style="List Bullet")
        elif isinstance(block, Table):
            _write_table(doc, block, cfg)
        elif isinstance(block, Figure):
            _write_figure(doc, block, cfg)
        elif isinstance(block, Callout):
            _write_callout(doc, block, cfg)
        elif isinstance(block, ChartPlaceholder):
            continue
        elif isinstance(block, PageBreak):
            continue


def _write_heading(doc, block: Heading, cfg: DocxConfig) -> None:
    if hasattr(doc, "add_heading"):
        doc.add_heading(_plain(block.text), level=max(1, min(int(block.level), 4)))
        return
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(_plain(block.text))
    run.font.bold = True
    _apply_run_font(run, cfg, max(12.0, 18.0 - max(1, min(int(block.level), 4))))


def _write_block_row(doc, block: BlockRow, cfg: DocxConfig, image_dir: Path | None = None) -> None:
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm

    columns = tuple(column for column in block.columns if column)
    if not columns:
        return
    if len(columns) == 1:
        render_blocks(doc, list(columns[0]), cfg, image_dir)
        return
    ratios = tuple(block.ratios or ()) + tuple(1.0 for _ in columns)
    ratios = tuple(max(0.1, float(value)) for value in ratios[: len(columns)])
    text_width = _page_size(cfg.page_size)[0] / 360000 - cfg.margin_cm[2] - cfg.margin_cm[3]
    total = sum(ratios) or 1.0
    widths = [text_width * value / total for value in ratios]
    table = doc.add_table(rows=1, cols=len(columns))
    table.autofit = False
    table.alignment = 1
    for index, width in enumerate(widths):
        table.columns[index].width = Cm(width)
        table.rows[0].cells[index].width = Cm(width)
        table.rows[0].cells[index].vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement("w:%s" % edge)
        element.set(qn("w:val"), "nil")
        borders.append(element)
    for existing in tbl_pr.findall(qn("w:tblBorders")):
        tbl_pr.remove(existing)
    _pr_put(tbl_pr, borders, _TBLPR_ORDER)
    _fixed_layout(table, widths)
    _cell_margins(table, 0.12)
    for cell, contents in zip(table.rows[0].cells, columns):
        render_blocks(cell, list(contents), cfg, image_dir)
        if len(cell.paragraphs) > 1 and not cell.paragraphs[0].text:
            cell._element.remove(cell.paragraphs[0]._p)
    doc.add_paragraph()

def _set_first_line_chars(ppr, chars: float, size: float) -> None:
    from docx.oxml.ns import qn

    ind = ppr.find(qn("w:ind"))
    if ind is None:
        from docx.oxml import OxmlElement

        ind = OxmlElement("w:ind")
        ppr.append(ind)
    ind.set(qn("w:firstLine"), str(int(round(chars * size * 20))))


def _zero_indent(ppr) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ind = ppr.find(qn("w:ind"))
    if ind is None:
        ind = OxmlElement("w:ind")
        ppr.append(ind)
    for attr in ("w:firstLine", "w:firstLineChars", "w:left", "w:leftChars", "w:hanging", "w:hangingChars"):
        ind.set(qn(attr), "0")


def _plain(text: str) -> str:
    value = str(text or "")
    value = re.sub(r"\*\*(.+?)\*\*", r"\1", value)
    value = value.replace("<br>", "\n")
    value = re.sub(r"</?[a-zA-Z][^>]*>", "", value)
    return value

def _write_paragraph(doc, block: Paragraph, cfg: DocxConfig) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    paragraph = doc.add_paragraph()
    if cfg.line_spacing_pt:
        from docx.shared import Pt

        paragraph.paragraph_format.line_spacing = Pt(cfg.line_spacing_pt)
    else:
        paragraph.paragraph_format.line_spacing = cfg.line_spacing
    if cfg.body_first_line_chars:
        # 居中和右对齐的段落不缩进（缩进 + 居中会偏移）
        if block.align not in (ALIGN_CENTER, ALIGN_RIGHT):
            _set_first_line_chars(paragraph._p.get_or_add_pPr(), cfg.body_first_line_chars, cfg.body_size)
    if block.align == ALIGN_CENTER:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif block.align == ALIGN_RIGHT:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    if block.lead:
        run = paragraph.add_run(_plain(block.lead))
        run.font.bold = True
        _apply_run_font(run, cfg, block.size)
    run = paragraph.add_run(_plain(block.text))
    _apply_run_font(run, cfg, block.size)

def _apply_run_font(run, cfg: DocxConfig, size: float | None = None) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    run.font.size = Pt(size or cfg.body_size)
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), cfg.body_font_asia)
    rfonts.set(qn("w:ascii"), cfg.body_font_latin)
    rfonts.set(qn("w:hAnsi"), cfg.body_font_latin)

def _write_table(doc, block: Table, cfg: DocxConfig) -> None:
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm

    headers = list(block.headers)
    rows = [list(r) for r in block.rows]
    if not headers and not rows:
        return
    cols = len(headers) or (len(rows[0]) if rows else 0)
    if cols == 0:
        return
    if block.caption:
        cap = doc.add_paragraph()
        _zero_indent(cap._p.get_or_add_pPr())
        cap_run = cap.add_run(_plain(block.caption))
        cap_run.font.bold = True
        _apply_run_font(cap_run, cfg)

    from .blocks import header_runs

    groups = block.groups if len(block.groups) == cols and any(block.groups) else ()
    offset = 2 if groups else int(bool(headers))
    table = doc.add_table(rows=offset + len(rows), cols=cols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    style_name = "Table Grid"
    try:
        styles = getattr(doc, "styles", None)
        if styles is not None:
            table.style = styles[style_name]
    except (KeyError, AttributeError):
        pass

    aligns = list(block.align) + ["l"] * (cols - len(block.align))
    # #329：锁定列宽优先，其余按「数值 / 日期 / 短标签 / 长说明」的宽度偏好分配；
    # 最小宽度合计超限不再无限缩字，改为提示改布局。
    if block.widths and len(block.widths) >= cols:
        widths = list(block.widths)  # 保留旧表显式宽度
        overflow_cm = max(0.0, sum(widths[:cols]) - _text_width(cfg))
    else:
        widths, overflow_cm = _auto_widths(headers, rows, cfg, block.lock_widths)

    def fill(cell_idx: int, row_obj, values: list[Any], bold: bool = False, header: bool = False) -> None:
        for i in range(cols):
            value = values[i] if i < len(values) else ""
            cell = row_obj.cells[i]
            if header and groups and not value:
                continue
            cell.text = ""
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.line_spacing = 1.0
            if header:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif aligns[i] == ALIGN_RIGHT:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            elif aligns[i] == ALIGN_CENTER:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run(_plain(str(value)))
            run.font.bold = bold
            _apply_run_font(run, cfg, cfg.table_font_size)

    if headers:
        repeat = block.repeat_headers if groups and isinstance(block.repeat_headers, bool) else cfg.repeat_header_row
        if groups:
            top = ["" for _ in headers]
            for i, end, title in header_runs(groups):
                top[i] = title or headers[i]
            fill(0, table.rows[0], top, bold=cfg.table_header_bold, header=True)
            headers = [h if g else "" for h, g in zip(headers, groups)]
        fill(offset - 1, table.rows[offset - 1], headers, bold=cfg.table_header_bold, header=True)
        for i in range(offset):
            if repeat:
                _repeat_header(table.rows[i])
            if groups:
                for cell in table.rows[i].cells:
                    cell.paragraphs[0].paragraph_format.keep_with_next = True
    for idx, row in enumerate(rows):
        fill(idx + offset, table.rows[idx + offset], row)
    for idx in block.keep_next:
        for cell in table.rows[idx + offset].cells:
            cell.paragraphs[0].paragraph_format.keep_with_next = True

    if widths:
        for i, width in enumerate(widths[:cols]):
            for row in table.rows:
                row.cells[i].width = Cm(width)
        _fixed_layout(table, widths[:cols])

    if cfg.table_style == "three_line":
        _three_line_borders(table, has_header=bool(headers))

    if block.note:
        note_para = doc.add_paragraph()
        _zero_indent(note_para._p.get_or_add_pPr())
        note_run = note_para.add_run(_plain(block.note))
        _apply_run_font(note_run, cfg, max(cfg.table_font_size - 0.5, 7.5))
    if overflow_cm > 0.05:
        warn_para = doc.add_paragraph()
        _zero_indent(warn_para._p.get_or_add_pPr())
        warn_run = warn_para.add_run(_plain(
            "列宽提示：本表列宽合计超出页面可用宽度约 %.1f 厘米，"
            "已优先保住数值与日期列的完整显示，说明列按语义换行。"
            "可选调整：减少列数、缩短长说明、缩小锁定列宽，或改横向排版后重新生成。"
            % overflow_cm
        ))
        warn_run.font.bold = True
        _apply_run_font(warn_run, cfg, max(cfg.table_font_size - 0.5, 7.5))
    if groups:
        for i, end, title in header_runs(groups):
            if not title:
                table.cell(0, i).merge(table.cell(1, i))
            elif end > i + 1:
                table.cell(0, i).merge(table.cell(0, end - 1))
    if block.merges:
        _apply_vmerge(table, block.merges, offset)
    doc.add_paragraph()

def _display_len(value: object) -> int:
    text = str(value)
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


def _fixed_layout(table, widths: list[float]) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    table.autofit = False
    tbl_pr = table._tbl.tblPr
    for tag in ("w:tblLayout", "w:tblW"):
        for existing in tbl_pr.findall(qn(tag)):
            tbl_pr.remove(existing)
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    _pr_put(tbl_pr, layout, _TBLPR_ORDER)
    total = OxmlElement("w:tblW")
    total.set(qn("w:type"), "dxa")
    total.set(qn("w:w"), str(int(sum(widths) * 567)))
    _pr_put(tbl_pr, total, _TBLPR_ORDER)
    grid = table._tbl.find(qn("w:tblGrid"))
    if grid is not None:
        for child in list(grid):
            grid.remove(child)
        for width in widths:
            col = OxmlElement("w:gridCol")
            col.set(qn("w:w"), str(int(width * 567)))
            grid.append(col)


def _text_width(cfg: DocxConfig) -> float:
    text_width = _page_size(cfg.page_size)[0] / 360000 - cfg.margin_cm[2] - cfg.margin_cm[3]
    return text_width if text_width > 0 else 16.0


_NUMBER_SUFFIXES = ("%", "\uff05", "\u5143", "\u4e07\u5143", "\u4e07", "\u4eba", "\u6b21", "\u7b14", "\u5355", "\u5c0f\u65f6", "\u5206\u949f", "\u5929")


def _number_like(value: object) -> bool:
    text = str(value).strip().replace(",", "").replace("\uff0c", "")
    if not text:
        return False
    for suffix in _NUMBER_SUFFIXES:
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
            break
    if text.startswith("-"):
        text = text[1:]
    return bool(text) and text.replace(".", "", 1).isdigit() and text.count(".") <= 1


def _date_like(value: object) -> bool:
    text = str(value).strip()
    if not text:
        return False
    for pattern in (r"^\d{4}[-/.\u5e74]\d{1,2}([-/.\u6708]\d{1,2}\u65e5?)?$", r"^\d{4}\u5e74\d{1,2}\u6708(\d{1,2}\u65e5)?$"):
        if re.match(pattern, text):
            return True
    return False


def _column_kind(header: object, values: list) -> str:
    """#329 \uff1a\u6570\u503c / \u65e5\u671f / \u77ed\u6807\u7b7e / \u957f\u8bf4\u660e \u56db\u7c7b\u5bbd\u5ea6\u504f\u597d\uff0c\u6309\u5185\u5bb9\u5224\u5b9a\u3002"""
    filled = [v for v in values if v.strip()]
    header_text = str(header or "")
    if filled:
        numeric_hits = sum(1 for v in filled if _number_like(v))
        if numeric_hits / len(filled) >= 0.6:
            return "numeric"
        date_hits = sum(1 for v in filled if _date_like(v))
        if date_hits / len(filled) >= 0.6:
            return "date"
    longest = max((_display_len(v) for v in filled), default=0)
    if longest and longest <= 6 and _display_len(header_text) <= 8:
        return "short"
    return "long"


def _auto_widths(headers: tuple, rows: tuple, cfg: DocxConfig, locks: tuple = ()) -> tuple:
    # #329\uff1a\u5148\u6263\u9875\u8fb9\u8ddd\u5f97\u5230\u53ef\u7528\u5bbd\u5ea6\uff0c\u518d\u6309\u5217\u7528\u9014\u5206\u914d\uff1b\u6570\u503c\u4e0e\u65e5\u671f\u5217\u4f18\u5148\u4fdd\u4f4f\u5b8c\u6574\u663e\u793a\uff0c
    # \u957f\u8bf4\u660e\u5217\u8d1f\u8d23\u6362\u884c\u3002\u6700\u5c0f\u5bbd\u5ea6\u5408\u8ba1\u8d85\u9650\u65f6\u4e0d\u518d\u5168\u8868\u7f29\u5b57\uff0c\u8fd4\u56de\u6ea2\u51fa\u91cf\u7531\u8c03\u7528\u65b9\u63d0\u793a\u6539\u5e03\u5c40\u3002
    text_width = _text_width(cfg)
    cols = len(headers) or 1
    lock_list = list(locks) + [None] * max(0, cols - len(locks))
    unit = 0.19
    padding = 0.36
    needs = []
    floors = []
    caps = []
    for idx in range(cols):
        header = headers[idx] if idx < len(headers) else ""
        values = [str(row[idx]) if idx < len(row) else "" for row in rows]
        kind = _column_kind(header, values)
        body = sorted(_display_len(v) for v in values if v.strip())
        widest = body[-1] if body else 0
        p90 = body[min(len(body) - 1, int(len(body) * 0.9))] if body else 0
        head_len = _display_len(header)
        if kind in ("numeric", "date"):
            need = max(head_len, widest)
            floor = min(unit * max(widest, 6) + padding, text_width * 0.5)
            cap = max(floor, unit * need + padding + 0.3)
        elif kind == "short":
            need = max(head_len, widest)
            floor = min(unit * max(widest, 2) + padding, 2.2)
            cap = max(floor, min(unit * need + padding, text_width * 0.3))
        else:
            need = max(head_len, p90)
            floor = 1.5
            cap = text_width * 0.55
        lock = lock_list[idx] if idx < len(lock_list) else None
        if isinstance(lock, (int, float)) and not isinstance(lock, bool) and lock > 0:
            floor = cap = float(lock)
        needs.append(max(need, 0.1))
        floors.append(round(floor, 2))
        caps.append(round(max(cap, floor), 2))
    pool = sum(needs) or 1.0
    widths = [text_width * need / pool for need in needs]
    for _ in range(12):
        for i in range(cols):
            if widths[i] > caps[i]:
                widths[i] = caps[i]
            elif widths[i] < floors[i]:
                widths[i] = floors[i]
        free = [i for i in range(cols) if floors[i] < widths[i] < caps[i] - 1e-6]
        remainder = text_width - sum(widths)
        if abs(remainder) < 0.01 or not free:
            break
        weight = sum(needs[i] for i in free) or 1.0
        for i in free:
            widths[i] += remainder * needs[i] / weight
    min_total = sum(floors)
    if min_total > text_width + 1e-6:
        return [round(w, 2) for w in floors], round(min_total - text_width, 2)
    total = sum(widths)
    if total > text_width + 1e-6:
        excess = total - text_width
        for i in range(cols):
            if excess <= 1e-6:
                break
            take = min(excess, widths[i] - floors[i])
            widths[i] -= take
            excess -= take
    total = sum(widths)
    if total < text_width - 1e-6:
        grow = [i for i in range(cols) if widths[i] < caps[i] - 1e-6]
        room = text_width - total
        weight = sum(needs[i] for i in grow) or 1.0
        for i in grow:
            add = min(room * needs[i] / weight, caps[i] - widths[i])
            widths[i] += add
    return [round(min(w, cap), 2) for w, cap in zip(widths, caps)], 0.0


def _apply_vmerge(table, merges, offset: int) -> None:
    """#324\uff1a\u6309 ((\u8d77\u59cb\u884c, \u8de8\u884c\u6570), ...) \u7ed9\u5217\u6302 w:vMerge\uff1b\u6570\u636e\u884c\u5e8f\u5373\u5408\u5e76\u533a\u6bb5\u884c\u5e8f\u3002"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    for col, runs in enumerate(merges):
        if not runs:
            continue
        for run in runs:
            try:
                start, span = int(run[0]), int(run[1])
            except (TypeError, ValueError, IndexError):
                continue
            if span < 2:
                continue
            for step in range(span):
                row_index = offset + start + step
                if row_index >= len(table.rows):
                    break
                cell = table.rows[row_index].cells[col]
                tc_pr = cell._tc.get_or_add_tcPr()
                for old in tc_pr.findall(qn("w:vMerge")):
                    tc_pr.remove(old)
                merge = OxmlElement("w:vMerge")
                if step == 0:
                    merge.set(qn("w:val"), "restart")
                _pr_put(tc_pr, merge, _TCPR_ORDER)


def _repeat_header(row) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tr_pr = row._tr.get_or_add_trPr()
    header = OxmlElement("w:tblHeader")
    header.set(qn("w:val"), "true")
    tr_pr.append(header)

# OOXML 规定 `w:tblPr` 的子元素必须按这个顺序出现（CT_TblPrBase 的 sequence）。
# 顺序错了 Word 可能忽略部分设置、或者干脆报「文件已损坏」。
_TBLPR_ORDER = (
    "tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize",
    "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook",
    "tblCaption", "tblDescription",
)

# 同理，`w:tcPr` 的 sequence（只列这里会用到的）。
_TCPR_ORDER = (
    "cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd", "noWrap",
    "tcMar", "textDirection", "tcFitText", "vAlign", "hideMark",
)


def _pr_put(parent, element, order: tuple[str, ...]) -> None:
    name = element.tag.split("}")[-1]
    rank = order.index(name) if name in order else len(order)
    for child in list(parent):
        child_name = child.tag.split("}")[-1]
        child_rank = order.index(child_name) if child_name in order else len(order)
        if child_rank > rank:
            child.addprevious(element)
            return
    parent.append(element)


def _cell_margins(table, margin: float = 0.10) -> None:
    """给整张表设单元格内边距（厘米）。

    python-docx 不暴露这个，只能写 `w:tblCellMar`。默认 0.10cm —— Word
    自己建表时的默认值就差不多是这个；不设的话文字会贴着格线，中文尤其挤。
    """
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    for existing in tbl_pr.findall(qn("w:tblCellMar")):
        tbl_pr.remove(existing)
    mar = OxmlElement("w:tblCellMar")
    for edge in ("top", "left", "bottom", "right"):
        item = OxmlElement("w:%s" % edge)
        item.set(qn("w:w"), str(int(float(margin) * 567)))  # cm -> twip
        item.set(qn("w:type"), "dxa")
        mar.append(item)
    _pr_put(tbl_pr, mar, _TBLPR_ORDER)


def _three_line_borders(table, has_header: bool = True) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement("w:%s" % edge)
        if edge in ("top", "bottom"):
            element.set(qn("w:val"), "single")
            element.set(qn("w:sz"), "12")
            element.set(qn("w:color"), "000000")
        else:
            element.set(qn("w:val"), "none")
            element.set(qn("w:sz"), "0")
        borders.append(element)
    for existing in tbl_pr.findall(qn("w:tblBorders")):
        tbl_pr.remove(existing)
    _pr_put(tbl_pr, borders, _TBLPR_ORDER)

    _cell_margins(table)

    if has_header and len(table.rows) > 0:
        for cell in table.rows[0].cells:
            tc_pr = cell._tc.get_or_add_tcPr()
            tc_borders = OxmlElement("w:tcBorders")
            bottom = OxmlElement("w:bottom")
            bottom.set(qn("w:val"), "single")
            bottom.set(qn("w:sz"), "6")
            bottom.set(qn("w:color"), "000000")
            tc_borders.append(bottom)
            for existing in tc_pr.findall(qn("w:tcBorders")):
                tc_pr.remove(existing)
            _pr_put(tc_pr, tc_borders, _TCPR_ORDER)

def _write_figure(doc, block: Figure, cfg: DocxConfig) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm

    path = Path(block.image_path)
    if not path.exists():
        logger.warning("docx 图表文件不存在，跳过: %s" % path)
        return
    width = block.width_cm
    try:
        from PIL import Image

        with Image.open(path) as image:
            pixel_width, pixel_height = image.size
        page_height = 27.94 if cfg.page_size.upper() == "LETTER" else 29.7
        max_height = page_height - cfg.margin_cm[0] - cfg.margin_cm[2] - 2.5
        if pixel_width and width * pixel_height / pixel_width > max_height:
            width = max_height * pixel_width / pixel_height
    except Exception:
        pass
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    run.add_picture(str(path), width=Cm(width))
    _zero_indent(paragraph._p.get_or_add_pPr())
    if block.caption:
        caption = doc.add_paragraph()
        caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _zero_indent(caption._p.get_or_add_pPr())
        run = caption.add_run(block.caption)
        _apply_run_font(run, cfg, max(cfg.table_font_size - 0.5, 8.0))

def _write_callout(doc, block: Callout, cfg: DocxConfig) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    paragraph = doc.add_paragraph()
    if block.title:
        title_run = paragraph.add_run(_plain(block.title) + "：")
        title_run.font.bold = True
        _apply_run_font(title_run, cfg)
    run = paragraph.add_run(_plain(block.text))
    _apply_run_font(run, cfg)

    shading = OxmlElement("w:shd")
    color = {"warning": "FFF4E5", "danger": "FDECEA"}.get(block.kind, "EEF4FF")
    shading.set(qn("w:fill"), color)
    paragraph._p.get_or_add_pPr().append(shading)

