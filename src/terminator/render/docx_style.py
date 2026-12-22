from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from terminator.logger import get_logger
from terminator.render.word_pagination import apply_point, short_row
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

from terminator.render.export_layout import (
    CELL_PADDING_CM, CELL_UNIT_CM, PX_PER_CM, fitted_rows, ratios_for, readable_px, table_measures,
)

logger = get_logger()
_ROW_PADDING_CM = 0.12


@dataclass
class DocxConfig:
    template: str = ""
    page_size: str = "A4"
    orientation: str = ""
    margin_cm: tuple[float, float, float, float] = (2.5, 2.5, 2.5, 2.0)
    heading_font_asia: str = "黑体"
    heading_font_latin: str = "Arial"
    heading_size: float = 16.0
    body_font_asia: str = "宋体"
    body_font_latin: str = "Times New Roman"
    body_size: float = 10.5
    line_spacing: float = 1.5
    line_spacing_pt: float = 0.0
    body_first_line_chars: float = 0.0
    body_space_before_pt: float | None = None
    body_space_after_pt: float = 0.0
    table_style: str = "three_line"
    table_font_size: float = 9.0
    table_full: bool = False
    table_line_pt: float = 0
    dense_size: float = 0
    formal: bool = False
    business: bool = False
    table_header_bold: bool = True
    repeat_header_row: bool = True
    repeat_table_context: bool = False
    table_segment_rows: int = 0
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
        if page.get("orientation") in ("portrait", "landscape"):
            cfg.orientation = page["orientation"]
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
        if body.get("space_before_pt") is not None:
            cfg.body_space_before_pt = float(body["space_before_pt"])
        cfg.body_space_after_pt = float(body.get("space_after_pt") or 0)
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
                if item.get("bold") is not None:
                    level["bold"] = bool(item["bold"])
                parsed.append(level)
            cfg.levels = parsed
        table = raw.get("table", {}) or {}
        cfg.formal = raw.get("preset") in ("formal", "business", "bulletin", "digest")
        cfg.business = raw.get("preset") == "business"
        cfg.table_full = table.get("width") == "full"
        cfg.table_line_pt = float(table.get("line_spacing_pt") or 0)
        cfg.dense_size = float(table.get("dense_size") or 0)
        cfg.table_style = str(table.get("style", cfg.table_style))
        cfg.table_font_size = float(table.get("font_size", cfg.table_font_size))
        cfg.table_header_bold = bool(table.get("header_bold", cfg.table_header_bold))
        cfg.repeat_header_row = bool(table.get("repeat_header_row", cfg.repeat_header_row))
        cfg.repeat_table_context = table.get("repeat_table_context") is True
        span = table.get("segment_rows")
        if type(span) is int and 5 <= span <= 200:
            cfg.table_segment_rows = span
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
    inherited = section.page_width and section.page_height and section.page_width > section.page_height
    if cfg.orientation == "landscape" or not cfg.orientation and inherited:
        width, height = height, width
    if cfg.orientation:
        from docx.enum.section import WD_ORIENT

        section.orientation = WD_ORIENT.LANDSCAPE if cfg.orientation == "landscape" else WD_ORIENT.PORTRAIT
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

def chart_paper(cfg, doc=None):
    """Printable geometry for the shared DOCX layout planner and preview."""
    from types import SimpleNamespace

    section = doc.sections[-1] if doc is not None and getattr(doc, "sections", None) else None
    width, height = _page_size(cfg.page_size)
    if cfg.orientation == "landscape":
        width, height = height, width
    top, bottom, left, right = cfg.margin_cm
    if section is not None:
        width, height = section.page_width or width, section.page_height or height
        top = section.top_margin.cm if section.top_margin is not None else top
        bottom = section.bottom_margin.cm if section.bottom_margin is not None else bottom
        left = section.left_margin.cm if section.left_margin is not None else left
        right = section.right_margin.cm if section.right_margin is not None else right
    return SimpleNamespace(width=max(0, width.cm - left - right), height=max(0, height.cm - top - bottom),
                           font=cfg.body_size, line_pt=cfg.line_spacing_pt or cfg.line_spacing * cfg.body_size,
                           after_pt=cfg.body_space_after_pt, before_pt=cfg.body_space_before_pt or 0)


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
        bold = level.get("bold")
        _set_style_font(style, asia, latin, size, bold if bold is None else bool(bold))
        _set_style_paragraph(style, level)
        if cfg.formal:
            from docx.shared import Pt, RGBColor
            style.font.color.rgb = RGBColor(30, 66, 92) if cfg.business else RGBColor(0, 0, 0)
            style.paragraph_format.keep_with_next = True
            if cfg.line_spacing_pt:
                style.paragraph_format.line_spacing = Pt(cfg.line_spacing_pt)
        # 标题里的中文字体常常被 Word 主题字体盖掉（w:rFonts 的 eastAsiaTheme）。
        # 显式清掉主题字体引用，配置的 asiatype 才真的生效 —— 这是「配置写了
        # 黑体、Word 里却是宋体」那类问题的根因。
        _clear_theme_fonts(style)
        applied = True
    return applied


def _clear_theme_fonts(style) -> None:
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
        from docx.shared import Pt

        normal_pf = doc.styles["Normal"].paragraph_format
        if cfg.line_spacing_pt:
            normal_pf.line_spacing = Pt(cfg.line_spacing_pt)
        else:
            normal_pf.line_spacing = cfg.line_spacing
        normal_pf.space_after = Pt(cfg.body_space_after_pt)
        if cfg.body_space_before_pt is not None:
            normal_pf.space_before = Pt(cfg.body_space_before_pt)
        elif cfg.formal:
            normal_pf.space_before = 0
        if cfg.formal:
            _clear_theme_fonts(doc.styles["Normal"])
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
    for position, block in enumerate(blocks):
        if isinstance(block, BlockRow):
            _write_block_row(doc, block, cfg, image_dir)
        elif isinstance(block, RawMarkdown):
            logger.warning("docx sink 收到未迁移的 RawMarkdown，走 markdown_to_blocks 兜底")
            render_blocks(doc, markdown_to_blocks(block.text), cfg, image_dir)
        elif isinstance(block, Heading):
            _write_heading(doc, block, cfg)
        elif isinstance(block, Paragraph):
            paragraph = _write_paragraph(doc, block, cfg)
            if position + 1 < len(blocks) and isinstance(ahead := blocks[position + 1], Figure):
                if not (ahead.word_placement and ahead.word_placement.figure_group):
                    paragraph.paragraph_format.keep_with_next = True
            if block.word_placement:
                apply_point(paragraph, block.word_placement.point)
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
        paragraph = doc.add_heading(_plain(block.text), level=max(1, min(int(block.level), 4)))
        if block.word_placement:
            apply_point(paragraph, block.word_placement.point)
        return
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(_plain(block.text))
    run.font.bold = True
    _apply_run_font(run, cfg, max(12.0, 18.0 - max(1, min(int(block.level), 4))))
    if block.word_placement:
        apply_point(paragraph, block.word_placement.point)


def _write_block_row(doc, block: BlockRow, cfg: DocxConfig, image_dir: Path | None = None) -> None:
    if block.paper_widths:
        _write_row_cells(doc, block.columns, block.paper_widths, cfg, image_dir)
        return
    ratios = ratios_for(block.ratios, len(block.columns))
    cells = [(column, ratio) for column, ratio in zip(block.columns, ratios) if column]
    if not cells:
        return
    columns, ratios = zip(*cells)
    available = _text_width(cfg, doc)
    minima = [readable_px(column) / PX_PER_CM + 2 * _ROW_PADDING_CM for column in columns]
    for start, widths in fitted_rows(minima, ratios, available):
        if len(widths) == 1:
            render_blocks(doc, list(columns[start]), cfg, image_dir)
        else:
            _write_row_cells(doc, columns[start:start + len(widths)], widths, cfg, image_dir)


def _write_row_cells(doc, columns, widths, cfg, image_dir) -> None:
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm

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
    _cell_margins(table, _ROW_PADDING_CM)
    short = all(all(isinstance(item, (Paragraph, Figure)) for item in column)
                and sum(len(item.text) for item in column if isinstance(item, Paragraph)) < 260 for column in columns)
    if short:
        table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
    for cell, contents in zip(table.rows[0].cells, columns):
        render_blocks(cell, list(contents), cfg, image_dir)
        if short:
            from docx.shared import Pt
            kpi = any(isinstance(b, Paragraph) and b.text.startswith("本期（") for b in contents)
            for para in cell.paragraphs:
                if not para.text:
                    continue
                _zero_indent(para._p.get_or_add_pPr())
                para.paragraph_format.line_spacing = 1.18
                para.paragraph_format.space_after = Pt(4)
                for run in para.runs:
                    run.font.size = Pt(14 if kpi and run.bold and para.text.startswith("本期") else 10 if run.bold else 9.5)
        if len(cell.paragraphs) > 1 and not cell.paragraphs[0].text and not cell.paragraphs[0]._p.xpath(".//w:drawing"):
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

def _write_paragraph(doc, block: Paragraph, cfg: DocxConfig):
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    paragraph = doc.add_paragraph()
    if cfg.line_spacing_pt:
        from docx.shared import Pt

        paragraph.paragraph_format.line_spacing = Pt(cfg.line_spacing_pt)
    else:
        paragraph.paragraph_format.line_spacing = cfg.line_spacing
    if cfg.body_first_line_chars:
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
    if block.inline_emphasis or (block.text.startswith("本期（") and "：**" in block.text):
        for index, text in enumerate(re.split(r"\*\*(.+?)\*\*",block.text)):
            if text:
                run = paragraph.add_run(_plain(text))
                if index % 2:
                    run.font.bold = True
                _apply_run_font(run, cfg, block.size)
    else:
        run = paragraph.add_run(_plain(block.text))
        _apply_run_font(run, cfg, block.size)

    if cfg.formal and re.match(r"^(图|表)\s*\d", paragraph.text):
        from docx.shared import Pt
        paragraph.paragraph_format.keep_with_next = True
        paragraph.paragraph_format.line_spacing = Pt(20)
        paragraph.paragraph_format.space_before = Pt(6)
        _zero_indent(paragraph._p.get_or_add_pPr())
        for part in paragraph.runs:
            part.font.size = Pt(12)
    return paragraph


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

def _segment_ranges(block: Table, size: int) -> list[tuple[int, int]]:
    """Plan row boundaries without bisecting a merged or kept-together group."""
    count = len(block.rows)
    if size <= 0 or count <= size:
        return [(0, count)]
    blocked = {i + 1 for i in block.keep_next}
    for runs in block.merges:
        for start, span in runs:
            blocked.update(range(start + 1, start + span))
    result = []
    start = 0
    while start < count:
        end = min(start + size, count)
        while end < count and end in blocked:
            end += 1
        result.append((start, end))
        start = end
    return result


def _table_layout(doc, block, cfg, headers, rows, cols):
    # Locked widths first, then the usual whole-table content measurements.
    available = _text_width(cfg, doc)
    if block.widths and len(block.widths) >= cols:
        widths = list(block.widths[:cols])
    else:
        widths = _auto_widths(headers or [""] * cols, rows, available, block.lock_widths)
    requested = sum(widths)
    if cfg.table_full and not block.widths and requested < available:
        flexible = [i for i in range(cols) if i >= len(block.lock_widths) or not block.lock_widths[i]]
        if flexible:
            for i in flexible:
                widths[i] += (available - requested) / len(flexible)
    overflow_cm = requested - available
    size = cfg.dense_size if cfg.dense_size and (cols >= 6 or overflow_cm > .01) else cfg.table_font_size
    if overflow_cm > 0:
        widths = [width * available / requested for width in widths]
    return widths, size


def _write_table(doc, block: Table, cfg: DocxConfig, *, segment=None, layout=None) -> None:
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
    repeat = block.repeat_headers if isinstance(block.repeat_headers, bool) else cfg.repeat_header_row
    # Only a standalone native table can repeat its headers across physical
    # pages; nested layout cells keep a normal caption instead.
    native_context = bool(repeat and block.caption and headers and rows and getattr(doc, "sections", None))
    if segment is None and native_context and cfg.table_segment_rows:
        ranges = _segment_ranges(block, cfg.table_segment_rows)
        if len(ranges) > 1:
            shared_layout = _table_layout(doc, block, cfg, headers, rows, cols)
            for part, (start, end) in enumerate(ranges, 1):
                caption = block.caption if part == 1 else f"{block.caption}（续表 {part}/{len(ranges)}）"
                merged = tuple(tuple((i - start, n) for i, n in runs if start <= i < end)
                               for runs in block.merges)
                policy = block.word_placement
                if part > 1 and policy:
                    policy = replace(policy, point=None)
                piece = replace(block, caption=caption, rows=block.rows[start:end], merges=merged,
                                note=block.note if end == len(rows) else "", word_placement=policy,
                                keep_next=tuple(i - start for i in block.keep_next if start <= i < end),
                                display_links=block.display_links[start:end],
                                display_alerts=block.display_alerts[start:end])
                _write_table(doc, piece, cfg, segment=(start + 1, end, len(rows)), layout=shared_layout)
            return
    repeated_context = native_context and (cfg.repeat_table_context or segment is not None)
    local = block.word_placement
    caption = local.point if local else None
    if block.caption and not repeated_context:
        title_paragraph = doc.add_paragraph()
        _table_caption(title_paragraph, block.caption, cfg, centered=block.caption_center)
        apply_point(title_paragraph, caption)
    elif repeated_context and caption and caption.page_before:
        # Word does not reliably honor pageBreakBefore inside a table cell.
        # A tiny native paragraph places the entire repeated header at the start;
        # it does not add another keep-with-next link through the header rows.
        from docx.shared import Pt

        boundary = doc.add_paragraph()
        boundary.paragraph_format.page_break_before = True
        boundary.paragraph_format.line_spacing = Pt(1)
        boundary.paragraph_format.space_before = boundary.paragraph_format.space_after = Pt(0)

    from .blocks import header_runs

    groups = block.groups if len(block.groups) == cols and any(block.groups) else ()
    first_header = int(repeated_context)
    offset = first_header + (2 if groups else int(bool(headers)))
    table = doc.add_table(rows=offset + len(rows), cols=cols)
    if block.caption:
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        label = OxmlElement("w:tblCaption")
        label.set(qn("w:val"), _plain(block.caption)[:160])
        _pr_put(table._tbl.tblPr, label, _TBLPR_ORDER)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    style_name = "Normal Table" if cfg.formal else "Table Grid"
    try:
        styles = getattr(doc, "styles", None)
        if styles is not None:
            table.style = styles[style_name]
    except (KeyError, AttributeError):
        pass

    aligns = list(block.align) + ["l"] * (cols - len(block.align))
    widths, size = layout or _table_layout(doc, block, cfg, headers, rows, cols)

    def fill(row_obj, values: list[Any], header: bool = False, row_index: int = -1) -> None:
        for i, cell in enumerate(row_obj.cells):
            value = values[i] if i < len(values) else ""
            if i < len(widths):
                cell.width = Cm(widths[i])
            if header and groups and not value:
                continue
            if header and cfg.business:
                from docx.oxml import OxmlElement
                from docx.oxml.ns import qn
                tint = OxmlElement("w:shd")
                tint.set(qn("w:fill"), "E6EFF5")
                _pr_put(cell._tc.get_or_add_tcPr(), tint, _TCPR_ORDER)
            paragraph = cell.paragraphs[0]
            from docx.shared import Pt
            pf = paragraph.paragraph_format
            pf.line_spacing = Pt(max(size + 2, cfg.table_line_pt)) if cfg.table_line_pt else 1.0
            if cfg.formal:
                pf.space_before = pf.space_after = Pt(0)
                _zero_indent(paragraph._p.get_or_add_pPr())
                pf.keep_with_next = header
            elif header:
                pf.keep_with_next = True
            if repeated_context and not header:
                pf.keep_together = False
            if header:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif aligns[i] == ALIGN_RIGHT:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            elif aligns[i] == ALIGN_CENTER:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run(_plain(str(value)))
            run.font.bold = header and cfg.table_header_bold
            _apply_run_font(run, cfg, size)
            if not header and (block.display_alerts or block.display_links):
                from docx.shared import RGBColor
                from .number_display import display_link

                alerts = block.display_alerts[row_index] if 0 <= row_index < len(block.display_alerts) else ()
                links = block.display_links[row_index] if 0 <= row_index < len(block.display_links) else ()
                link = display_link(links[i], {"kind": "link"}) if i < len(links) else None
                if link:
                    from docx.opc.constants import RELATIONSHIP_TYPE
                    from docx.oxml import OxmlElement
                    from docx.oxml.ns import qn

                    relation = paragraph.part.relate_to(link, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
                    hyperlink = OxmlElement("w:hyperlink")
                    hyperlink.set(qn("r:id"), relation)
                    run.font.color.rgb = RGBColor.from_string("216199")
                    run.font.underline = True
                    hyperlink.append(run._r)
                    paragraph._p.append(hyperlink)
                if i < len(alerts) and alerts[i] is True:
                    run.font.color.rgb = RGBColor.from_string("A61D24")

    table_rows = iter(table.rows)
    if repeated_context:
        context_row = next(table_rows)
        cell = context_row.cells[0]
        if cols > 1:
            cell = cell.merge(context_row.cells[-1])
        cell.width = Cm(sum(widths))
        count = segment[2] if segment else len(rows)
        label = f"{block.caption} · 本表展示 {count} 行"
        if segment:
            label += f" · 本段第 {segment[0]} 至 {segment[1]} 行"
        _table_caption(cell.paragraphs[0], label, cfg, inside=True)
        if caption:
            apply_point(cell.paragraphs[0], replace(caption, page_before=None))
        _row_flag(context_row, "cantSplit", True)
        _repeat_header(context_row)
    if headers:
        levels = [headers]
        if groups:
            top = ["" for _ in headers]
            for i, end, title in header_runs(groups):
                top[i] = title or headers[i]
            levels = [top, [h if g else "" for h, g in zip(headers, groups)]]
        for values in levels:
            header = next(table_rows)
            fill(header, values, header=True)
            if repeat:
                _row_flag(header, "cantSplit", True)
                _repeat_header(header)
            for cell in header.cells:
                cell.paragraphs[0].paragraph_format.keep_with_next = True
    keep = set(block.keep_next)
    for idx, (row_obj, row) in enumerate(zip(table_rows, rows)):
        if local and local.data_rows:
            _row_flag(row_obj, "cantSplit", local.data_rows == "keep_short" and short_row(row, widths, size))
        elif repeated_context:
            # Let Word wrap and split very long Chinese cell text. Do not
            # force a calculated row height, or keep an entire page-tall row.
            _row_flag(row_obj, "cantSplit", False)
        fill(row_obj, row, row_index=idx)
        if idx in keep:
            for cell in row_obj.cells:
                cell.paragraphs[0].paragraph_format.keep_with_next = True

    if widths:
        _fixed_layout(table, widths[:cols])

    if cfg.table_style == "three_line":
        _three_line_borders(table, header_row=offset - 1 if headers else None)
    elif cfg.formal:
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        borders = OxmlElement("w:tblBorders")
        for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
            border = OxmlElement("w:" + side)
            for key, value in (("val", "single"), ("sz", "4"), ("color", "444444")):
                border.set(qn("w:" + key), value)
            borders.append(border)
        _pr_put(table._tbl.tblPr, borders, _TBLPR_ORDER)

    if block.note:
        note_para = doc.add_paragraph()
        _zero_indent(note_para._p.get_or_add_pPr())
        note_run = note_para.add_run(_plain(block.note))
        _apply_run_font(note_run, cfg, max(cfg.table_font_size - 0.5, 7.5))
        apply_point(note_para, block.word_note)
    if groups:
        for i, end, title in header_runs(groups):
            if not title:
                table.cell(first_header, i).merge(table.cell(first_header + 1, i))
            elif end > i + 1:
                table.cell(first_header, i).merge(table.cell(first_header, end - 1))
    if block.merges:
        _apply_vmerge(table, block.merges, offset)
    if block.note and block.word_note and block.word_note.keep_next is True:
        from docx.shared import Pt

        note_para.paragraph_format.space_after = Pt(6)
        return
    gap = doc.add_paragraph()
    if cfg.formal:
        from docx.shared import Pt
        gap.paragraph_format.line_spacing = Pt(7)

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


def _text_width(cfg: DocxConfig, container) -> float:
    width = getattr(container, "width", None)
    if width is not None:
        return max(0.1, width.cm - 2 * _ROW_PADDING_CM)
    if getattr(container, "sections", None):
        section = container.sections[-1]
        if section.page_width and section.left_margin is not None and section.right_margin is not None:
            actual = (section.page_width - section.left_margin - section.right_margin) / 360000
            if actual > 0:
                return actual
    text_width = _page_size(cfg.page_size)[0] / 360000 - cfg.margin_cm[2] - cfg.margin_cm[3]
    return text_width if text_width > 0 else 16.0


def _auto_widths(headers: list, rows: list, text_width: float, locks: tuple = ()) -> list[float]:
    unit, padding = CELL_UNIT_CM, CELL_PADDING_CM
    needs, widths, caps = [], [], []
    for kind, head_len, widest, p90, lock in table_measures(headers, rows, locks):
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
        if lock is not None:
            floor = cap = lock
        needs.append(max(need, 0.1))
        widths.append(round(floor, 2))
        caps.append(round(max(cap, floor), 2))
    remaining = text_width - sum(widths)
    while remaining > 1e-6:
        free = [index for index, width in enumerate(widths) if width < caps[index]]
        if not free:
            break
        share = remaining / sum(needs[index] for index in free)
        for index in free:
            widths[index] = min(caps[index], widths[index] + share * needs[index])
        remaining = text_width - sum(widths)
    return widths


def _apply_vmerge(table, merges, offset: int) -> None:
    rows = [row.tc_lst for row in table._tbl.tr_lst[offset:]]
    for column, runs in enumerate(merges):
        for start, span in runs:
            for index in range(start, start + span):
                rows[index][column].vMerge = "restart" if index == start else "continue"


def _table_caption(paragraph, text: str, cfg: DocxConfig, *, inside: bool = False, centered: bool = False) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    _zero_indent(paragraph._p.get_or_add_pPr())
    pf = paragraph.paragraph_format
    pf.keep_with_next = True
    pf.keep_together = True
    if inside or centered:
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if inside:
        pf.line_spacing = 1.0
        pf.space_before = pf.space_after = Pt(2)
    elif cfg.formal:
        pf.line_spacing = Pt(20)
        pf.space_before = Pt(6)
    run = paragraph.add_run(_plain(text))
    run.bold = True
    _apply_run_font(run, cfg, 12 if cfg.formal else None)


def _row_flag(row, tag: str, enabled: bool) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    prop = row._tr.get_or_add_trPr()
    element = OxmlElement("w:" + tag)
    element.set(qn("w:val"), "true" if enabled else "false")
    _pr_put(prop, element, ("cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter",
                           "cantSplit", "trHeight", "tblHeader", "tblCellSpacing", "jc", "hidden"))


def _repeat_header(row) -> None:
    _row_flag(row, "tblHeader", True)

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
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    for existing in tbl_pr.findall(qn("w:tblCellMar")):
        tbl_pr.remove(existing)
    mar = OxmlElement("w:tblCellMar")
    for edge in ("top", "left", "bottom", "right"):
        item = OxmlElement("w:%s" % edge)
        item.set(qn("w:w"), str(int(float(margin) * 567)))
        item.set(qn("w:type"), "dxa")
        mar.append(item)
    _pr_put(tbl_pr, mar, _TBLPR_ORDER)


def _three_line_borders(table, header_row: int | None = 0) -> None:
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

    if header_row is not None:
        for cell in table.rows[header_row].cells:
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
    from io import BytesIO

    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm

    path = Path(block.image_path) if block.image_bytes is None else None
    source = BytesIO(block.image_bytes) if block.image_bytes is not None else str(path)
    if path is not None and not path.exists():
        logger.warning("docx 图表文件不存在，跳过: %s" % path)
        return
    from terminator.render.word_pagination import chart_text_height

    place = block.word_placement
    grouped = bool(place and place.figure_group)
    before = markdown_to_blocks(place.figure_lead) if grouped and place.figure_lead else []
    after = markdown_to_blocks(place.figure_note) if grouped and place.figure_note else []
    upper = block.caption_block
    range_text = place.figure_range if place else ""
    width = min(block.width_cm, _text_width(cfg, doc))
    downgrade = False
    try:
        from PIL import Image

        with Image.open(source) as image:
            pixel_width, pixel_height = image.size
        ratio = pixel_height / pixel_width if pixel_width else 0
        paper = chart_paper(cfg, doc)
        original_limit = paper.height - 2.5
        max_height = original_limit
        if grouped or range_text:
            caption_text = (upper.lead + upper.text) if upper is not None else block.caption
            reserved = chart_text_height(paper, caption_text, range_text,
                                         place.figure_lead if grouped else "", place.figure_note if grouped else "") + .9
            max_height = max(.1, paper.height - reserved)
            if grouped and ratio and max_height < min(width * ratio, original_limit) * .78:
                # A very long explanation must not force an unreadable image.
                downgrade = True
                max_height = max(.1, paper.height - chart_text_height(paper, caption_text, range_text) - .9)
        if ratio and width * ratio > max_height:
            width = max(.1, max_height / ratio)
    except (ImportError, OSError, ValueError, ZeroDivisionError):
        pass

    if downgrade:
        render_blocks(doc, before, cfg)
        _write_paragraph(doc, Paragraph(text="说明过长，图形与题注另页保留，避免压缩到不可读。", size=8.5), cfg)
        before = []
    for lead in before:
        if isinstance(lead, Paragraph):
            lead_p = _write_paragraph(doc, lead, cfg)
            lead_p.paragraph_format.keep_together = True
            lead_p.paragraph_format.keep_with_next = True
        else:
            render_blocks(doc, [lead], cfg)
    if upper is not None:
        upper_p = _write_paragraph(doc, replace(upper, align=ALIGN_CENTER), cfg)
        upper_p.paragraph_format.keep_together = True
        upper_p.paragraph_format.keep_with_next = True
    if range_text:
        upper_range = _write_paragraph(doc, Paragraph(text=range_text, size=9, align=ALIGN_CENTER), cfg)
        upper_range.paragraph_format.keep_together = True
        upper_range.paragraph_format.keep_with_next = True
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run()
    if cfg.line_spacing_pt:
        paragraph.paragraph_format.line_spacing = 1.0
    if block.caption or (after and not downgrade):
        paragraph.paragraph_format.keep_with_next = True
    lower_caption = place.point if place and block.caption else None
    if grouped and place.point and place.point.page_before is not None:
        # Apply a requested break to the first paragraph belonging to this figure.
        chain = len(before) + int(upper is not None) + int(bool(range_text)) + 1
        if all(isinstance(item, Paragraph) for item in before):
            doc.paragraphs[-chain].paragraph_format.page_break_before = place.point.page_before
    elif lower_caption and lower_caption.page_before is not None:
        paragraph.paragraph_format.page_break_before = lower_caption.page_before
    picture = run.add_picture(BytesIO(block.image_bytes) if block.image_bytes is not None else source, width=Cm(width))
    if block.description:
        picture._inline.docPr.set("descr", block.description)
    _zero_indent(paragraph._p.get_or_add_pPr())
    if block.caption:
        caption = doc.add_paragraph()
        caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _zero_indent(caption._p.get_or_add_pPr())
        run = caption.add_run(block.caption)
        _apply_run_font(run, cfg, max(cfg.table_font_size - 0.5, 8.0))
        if lower_caption:
            apply_point(caption, replace(lower_caption, page_before=None))
        if grouped:
            caption.paragraph_format.keep_together = True
            if after and not downgrade:
                caption.paragraph_format.keep_with_next = True
    for i, note in enumerate(after):
        if isinstance(note, Paragraph):
            note_p = _write_paragraph(doc, note, cfg)
            if not downgrade:
                note_p.paragraph_format.keep_together = True
                if i + 1 < len(after):
                    note_p.paragraph_format.keep_with_next = True
        else:
            render_blocks(doc, [note], cfg)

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

