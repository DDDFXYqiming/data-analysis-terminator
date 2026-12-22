from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from terminator.config.profile import load_profile, load_report_spec
from terminator.logger import get_logger
from terminator.render.blocks import (
    ALIGN_CENTER,
    BlockRow,
    Callout,
    ChartPlaceholder,
    Figure,
    Heading,
    Paragraph,
    Table,
    markdown_to_blocks,
)
from terminator.render.chart_docx import chart_for_placeholder
from terminator.render.share_charts import chart_details
from terminator.render.docx_style import DocxConfig, build_document, render_blocks, _text_width, _ROW_PADDING_CM
from terminator.render.export_layout import fitted_rows, ratios_for, paper_minimum
from terminator.render.markdown import (
    _build_filename_vars,
    _report_data_to_dict,
    _resolve_filename,
    build_markdown_content,
)
from terminator.render.sanitize import (
    collect_banned_words,
    collect_label_texts,
    sanitize_output_protecting_labels,
)

from terminator.render.word_pagination import Controls

logger = get_logger()


def render_all_docx(
    report_data,
    narratives: dict[str, str],
    output_dir: Path,
    profile_path: str | None = None,
) -> dict[str, Path]:
    spec = load_report_spec(profile_path)
    if not spec.docx_outputs:
        return {}

    profile = load_profile(profile_path)
    profile_dir = profile.get("_dir")
    content_templates = dict(profile.get("render", {}).get("content_templates", {}) or {})
    from terminator.render.markdown import _numbering_config

    content_templates["numbering"] = _numbering_config(profile)
    content_templates["column_notes"] = dict(
        (profile.get("render", {}) or {}).get("column_notes") or {}
    )
    content_templates["_output_target"] = "docx"
    content_templates["_number_display"] = (profile.get("render") or {}).get("number_display")

    cfg = DocxConfig.from_profile(profile)
    content_templates["_publication"] = cfg.formal
    content_templates["_charts_enabled"] = cfg.charts

    data_dict = _report_data_to_dict(report_data)
    content_templates["report_title"] = _resolve_filename(
        profile.get("report", {}).get("title", ""), _build_filename_vars(data_dict)
    )
    banned_words = collect_banned_words(profile)
    protected_labels = collect_label_texts(data_dict)
    filename_vars = _build_filename_vars(data_dict)

    output_dir.mkdir(parents=True, exist_ok=True)
    chart_dir = output_dir / "_charts"

    from terminator.render.table_section import TableNumbering

    numbering = TableNumbering(content_templates.get("numbering"))

    result: dict[str, Path] = {}
    for output_spec in spec.docx_outputs:
        header_text = str(cfg.header_text or "").replace("{report_title}", content_templates["report_title"])
        doc = build_document(cfg, profile_dir=Path(profile_dir) if profile_dir else None, header_text=header_text)
        content_templates["_chart_paper_width"] = _text_width(cfg, doc)
        from terminator.render.docx_style import chart_paper

        content_templates["_chart_paper"] = chart_paper(cfg, doc)

        controls = Controls()
        content_templates["_word_local_controls"] = controls
        markdown = build_markdown_content(
            spec, output_spec, data_dict, narratives, content_templates, numbered_chapter_headings=True,
        )
        markdown = sanitize_output_protecting_labels(markdown, banned_words, protected_labels)
        for key, layout in controls.registered.items():
            if layout.figure_lead or layout.figure_note:
                controls.registered[key] = replace(
                    layout,
                    figure_lead=sanitize_output_protecting_labels(layout.figure_lead, banned_words, protected_labels),
                    figure_note=sanitize_output_protecting_labels(layout.figure_note, banned_words, protected_labels),
                )
        blocks = _blocks_with_charts(
            markdown_to_blocks(markdown, word_controls=controls),
            data_dict,
            chart_dir,
            cfg.charts,
            _period_from_title(content_templates["report_title"]),
            numbering,
            _theme_primary(profile),
            content_templates.get("chart_defaults"),
            _text_width(cfg, doc),
        )
        blocks = _align_captions(blocks, numbering)

        render_blocks(doc, blocks, cfg)

        resolved = _resolve_filename(output_spec.filename, filename_vars)
        output_path = output_dir / resolved
        from terminator.render.prose_anchors import finish_word

        finish_word(doc)
        doc.save(str(output_path))
        result[output_spec.key] = output_path
        logger.info("Written: %s" % output_path)

    return result


def _theme_primary(profile: dict) -> str:
    theme = (profile.get("render", {}) or {}).get("theme") or {}
    color = theme.get("primary_color")
    return str(color).strip() if isinstance(color, str) else ""


def _blocks_with_charts(
    blocks: list,
    report_data: dict,
    chart_dir: Path,
    charts_enabled: bool,
    period: str = "",
    numbering=None,
    primary_color: str = "",
    chart_defaults: dict | None = None,
    available: float | None = None,
) -> list:
    raw = report_data.get("raw", {}) or {}
    numbered = bool(numbering is not None and getattr(numbering, "enabled", False))
    chapter = 0
    index = 0

    def visit(blocks: list, width: float | None = None) -> list:
        nonlocal chapter, index
        out = []
        for block in blocks:
            if isinstance(block, BlockRow):
                if available is None:
                    out.append(BlockRow(tuple(tuple(visit(list(column))) for column in block.columns), block.ratios))
                    continue
                cells = [(c, ratio) for c, ratio in zip(block.columns, ratios_for(block.ratios, len(block.columns))) if c]
                minima = [paper_minimum(c, raw) + 2 * _ROW_PADDING_CM for c, _ in cells]
                weights = [ratio for _, ratio in cells]
                for start, widths in fitted_rows(minima, weights, width or available):
                    if start == 0 and len(widths) < len(cells):
                        logger.info("Word 并排内容超出版心，按原顺序分行：列数=%d，版心=%.2f cm", len(cells), width or available)
                    if len(widths) == 1:
                        out.extend(visit(list(cells[start][0]), width))
                        continue
                    columns = tuple(tuple(visit(list(cells[start+i][0]), size - 2 * _ROW_PADDING_CM))
                                    for i, size in enumerate(widths))
                    out.append(BlockRow(columns, tuple(weights[start:start+len(widths)]), tuple(widths)))
                continue
            if isinstance(block, Heading):
                if re.match(r"^[一二三四五六七八九十]+、", str(getattr(block, "text", ""))):
                    chapter += 1
                    index = 0
                out.append(block)
                continue
            if not isinstance(block, ChartPlaceholder):
                out.append(block)
                continue
            label = _placeholder_label(block.text)
            if not charts_enabled:
                out.append(Callout(text=f"{label}：本报告未启用图表。", kind="info"))
                continue
            args = (block.text, raw, chart_dir, primary_color, chart_defaults)
            path, title = chart_for_placeholder(*args, width) if width else chart_for_placeholder(*args)
            if path:
                layout = block.word_placement
                caption = ""
                if not numbered and not (layout and layout.figure_continued):
                    index += 1
                    caption = "图%d-%d %s" % (chapter or 1, index, title)
                    if period and period not in caption:
                        caption = "%s（%s）" % (caption, period)
                detail = chr(10).join(chart_details(block.text, raw))
                upper = None
                if layout and layout.caption_above:
                    if layout.figure_group and out and isinstance(out[-1], Paragraph):
                        upper = out.pop()
                    else:
                        if out and isinstance(out[-1], Paragraph):
                            out[-1] = replace(out[-1], word_placement=layout)
                        if not (layout.figure_range or layout.figure_width):
                            layout = None
                out.append(Figure(image_path=path, width_cm=layout.figure_width if layout and layout.figure_width else 15.5,
                                  caption=caption, caption_block=upper, description=detail, word_placement=layout))
                continue
            logger.warning("图表未能生成，已在文档中标注: %s", label)
            if block.word_placement and block.word_placement.figure_lead:
                out.extend(markdown_to_blocks(block.word_placement.figure_lead))
            out.append(Callout(text=f"{label}：图表生成失败，数据可能缺失。", kind="warning"))
            out.extend(markdown_to_blocks(chr(10).join(chart_details(block.text, raw))))
            if block.word_placement and block.word_placement.figure_note:
                out.extend(markdown_to_blocks(block.word_placement.figure_note))
        return out


    return visit(blocks)


def _period_from_title(title: str) -> str:
    match = re.search(r"(\d{4}年\d{1,2}(?:\s*-\s*\d{1,2})?月)", str(title or ""))
    if not match:
        return ""
    return re.sub(r"\s+", "", match.group(1))


def _align_captions(blocks: list, numbering) -> list:
    if numbering is None or not getattr(numbering, "enabled", False):
        return blocks
    prefixes = [
        str(prefix) for prefix in (numbering.table_prefix, numbering.figure_prefix) if str(prefix)
    ]
    if not prefixes:
        return blocks
    pattern = re.compile(
        r"^(?:%s)\s*\d+(?:[-—–.]\d+)?\s" % "|".join(re.escape(prefix) for prefix in prefixes)
    )
    out: list = []
    for position, block in enumerate(blocks):
        if isinstance(block, Paragraph):
            text = str(block.lead or block.text or "").strip()
            if text and len(text) <= 24 and pattern.match(text):
                out.append(Paragraph(text=block.text, lead=block.lead, align=ALIGN_CENTER,
                                     word_placement=block.word_placement))
                continue
        out.append(block)
    return out


def _placeholder_label(text: str) -> str:
    parts = [part.strip() for part in text.replace("[图表]", "", 1).split("|")]
    title = parts[5] if len(parts) > 5 else ""
    if title:
        return title
    return parts[0] if parts and parts[0] else "图表"

