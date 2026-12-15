from __future__ import annotations

import re
from pathlib import Path

from terminator.config.profile import load_profile, load_report_spec
from terminator.logger import get_logger
from terminator.render.blocks import (
    ALIGN_CENTER,
    Callout,
    ChartPlaceholder,
    Figure,
    Heading,
    Paragraph,
    Table,
    markdown_to_blocks,
)
from terminator.render.chart_docx import chart_for_placeholder
from terminator.render.docx_style import DocxConfig, build_document, render_blocks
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
    # docx 是「先渲染 markdown，再转 block 流」的，所以这里必须和
    # markdown.py 塞同样的两个渲染期参数，否则 Word 里永远没有编号和列注
    # —— 而 markdown 有。同一份配置两种产物不一致，最难发现。
    #
    # 它们放在 content_templates **旁边**（同一个 dict 里），因为它俩不是
    # 模板内容，是渲染期参数；`render_table_section` 就是从这个 dict 读的。
    from terminator.render.markdown import _numbering_config

    content_templates["numbering"] = _numbering_config(profile)
    content_templates["column_notes"] = dict(
        (profile.get("render", {}) or {}).get("column_notes") or {}
    )
    content_templates["_output_target"] = "docx"

    cfg = DocxConfig.from_profile(profile)

    data_dict = _report_data_to_dict(report_data)
    content_templates["report_title"] = _resolve_filename(
        profile.get("report", {}).get("title", ""), _build_filename_vars(data_dict)
    )
    banned_words = collect_banned_words(profile)
    protected_labels = collect_label_texts(data_dict)
    filename_vars = _build_filename_vars(data_dict)

    output_dir.mkdir(parents=True, exist_ok=True)
    chart_dir = output_dir / "_charts"

    # 编号对象在这里建一次，同时给 `_blocks_with_charts`（判 enabled）和
    # `_align_captions`（取 prefix）用。
    from terminator.render.table_section import TableNumbering

    numbering = TableNumbering(content_templates.get("numbering"))

    result: dict[str, Path] = {}
    for output_spec in spec.docx_outputs:
        header_text = str(cfg.header_text or "").replace("{report_title}", content_templates["report_title"])
        doc = build_document(cfg, profile_dir=Path(profile_dir) if profile_dir else None, header_text=header_text)

        markdown = build_markdown_content(spec, output_spec, data_dict, narratives, content_templates)
        markdown = sanitize_output_protecting_labels(markdown, banned_words, protected_labels)
        blocks = _blocks_with_charts(
            markdown_to_blocks(markdown),
            data_dict,
            chart_dir,
            cfg.charts,
            _period_from_title(content_templates["report_title"]),
            numbering,
            _theme_primary(profile),
            content_templates.get("chart_defaults"),
        )
        blocks = _align_captions(blocks, numbering)

        render_blocks(doc, blocks, cfg)

        resolved = _resolve_filename(output_spec.filename, filename_vars)
        output_path = output_dir / resolved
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
) -> list:
    raw = report_data.get("raw", {}) or {}
    numbered = bool(numbering is not None and getattr(numbering, "enabled", False))
    out: list = []
    # 章号与图序：只在**没开编号**时用来自己拼图注。
    # 开了编号时，图注由正文里那条「图 N-M 标题」段落承担（`_align_captions`
    # 会把它居中），Figure 再带一个 caption 就重复了。
    chapter = 0
    index = 0
    for block in blocks:
        # 章号：`一、总量与趋势` 这种中文序号的 Heading 算一章，图序回到 1。
        # 只在没开编号时影响图注（开了编号时编号由正文段落自己出）。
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
        path, title = chart_for_placeholder(block.text, raw, chart_dir, primary_color, chart_defaults)
        if path:
            caption = ""
            if not numbered:
                index += 1
                caption = "图%d-%d %s" % (chapter or 1, index, title)
                if period and period not in caption:
                    caption = "%s（%s）" % (caption, period)
            out.append(Figure(image_path=path, width_cm=15.5, caption=caption))
            continue
        # 走到这里说明「配了图、也有位置，但没画出来」 —— 必须让人看见
        logger.warning("图表未能生成，已在文档中标注: %s", label)
        out.append(Callout(text=f"{label}：图表生成失败，数据可能缺失。", kind="warning"))
    return out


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
                out.append(Paragraph(text=block.text, lead=block.lead, align=ALIGN_CENTER))
                continue
        out.append(block)
    return out


def _placeholder_label(text: str) -> str:
    """从 `[图表] metric|rows|…|标题|…` 里取出人能读的名字。

    取标题（第 6 段）优先，没有就退回 metric id —— 两者都比整行参数可读。
    """
    parts = [part.strip() for part in text.replace("[图表]", "", 1).split("|")]
    title = parts[5] if len(parts) > 5 else ""
    if title:
        return title
    return parts[0] if parts and parts[0] else "图表"

