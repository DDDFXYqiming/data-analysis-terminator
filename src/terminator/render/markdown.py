from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from terminator.config.profile import load_profile, load_report_spec
from terminator.config.schema import SectionSpec
from terminator.logger import get_logger
from terminator.render.renderers_core import report_period_label
from terminator.render.table_section import TableNumbering, _apply_refs
from terminator.render.sanitize import (
    collect_banned_words,
    collect_label_texts,
    sanitize_output_protecting_labels,
)

logger = get_logger()


def _import_renderers():
    from terminator.render.renderers import (
        render_attribution_table,
        render_daily_anomaly_actions,
        render_daily_overall,
        render_daily_title,
        render_daily_top_problems,
        render_generic_summary,
        render_placeholder,
        render_report_header,
        render_samples_cards,
        render_section_overview,
        render_summary_overall,
        render_two_chapter_overall,
        render_two_chapter_top_items,
        render_warning_table,
        render_table_section,
    )

    return {
        "generic_summary": render_generic_summary,
        "placeholder": render_placeholder,
        "report_header": render_report_header,
        "section_overview": render_section_overview,
        "warning_table": render_warning_table,
        "attribution_table": render_attribution_table,
        "samples_cards": render_samples_cards,
        "daily_title": render_daily_title,
        "daily_overall": render_daily_overall,
        "daily_top_problems": render_daily_top_problems,
        "daily_anomaly_actions": render_daily_anomaly_actions,
        "two_chapter_overall": render_two_chapter_overall,
        "two_chapter_top_items": render_two_chapter_top_items,
        "summary_overall": render_summary_overall,
        "table_section": render_table_section,
        "daily_header": render_report_header,
        "daily_overview": render_section_overview,
        "daily_warning": render_warning_table,
        "daily_attribution": render_attribution_table,
        "daily_samples": render_samples_cards,
    }


MARKDOWN_SECTION_RENDERERS: dict[str, Callable] = {}


def _ensure_registry():
    global MARKDOWN_SECTION_RENDERERS
    if not MARKDOWN_SECTION_RENDERERS:
        MARKDOWN_SECTION_RENDERERS = _import_renderers()


def render_section(
    report_data: dict,
    narratives: dict,
    section: SectionSpec,
    profile_config: dict | None = None,
) -> str:
    _ensure_registry()
    fallback = MARKDOWN_SECTION_RENDERERS["placeholder"]
    renderer = MARKDOWN_SECTION_RENDERERS.get(section.renderer) or fallback
    return renderer(report_data, narratives, section, profile_config)


def render_all_markdown(
    report_data,
    narratives: dict[str, str],
    output_dir: Path,
    profile_path: str | None = None,
) -> dict[str, Path]:
    _ensure_registry()

    spec = load_report_spec(profile_path)
    profile = load_profile(profile_path)
    profile_config = dict(profile.get("render", {}).get("content_templates", {}) or {})
    # 编号配置只读一次，由 `build_markdown_content` 建 `TableNumbering`。
    # 放在 content_templates 旁边而不是里面：它是渲染期参数，不是模板内容。
    profile_config["numbering"] = _numbering_config(profile)
    # 列注写在 `render.yaml` 顶层（和 `theme` / `ledgers` 并列），不在
    # `content_templates` 里面。不搬进来的话 `render_table_section` 拿到的是
    # 空映射 —— 配了也静默不生效，成品里就是少一行说明。
    profile_config["column_notes"] = dict(
        (profile.get("render", {}) or {}).get("column_notes") or {}
    )

    data_dict = _report_data_to_dict(report_data)
    period_vars = _build_filename_vars(data_dict)
    profile_config["report_title"] = _resolve_filename(profile.get("report", {}).get("title", ""), period_vars)
    banned_words = collect_banned_words(profile)
    protected_labels = collect_label_texts(data_dict)
    output_dir.mkdir(parents=True, exist_ok=True)

    filename_vars = period_vars

    result = {}
    for output_spec in spec.markdown_outputs:
        content = build_markdown_content(spec, output_spec, data_dict, narratives, profile_config)
        content = sanitize_output_protecting_labels(content, banned_words, protected_labels)
        resolved_filename = _resolve_filename(output_spec.filename, filename_vars)
        output_path = output_dir / resolved_filename
        output_path.write_text(content, encoding="utf-8")
        result[output_spec.key] = output_path
        logger.info("Written: %s" % output_path)

    return result


def _numbering_config(profile: dict) -> dict:
    docx = (profile.get("render", {}) or {}).get("docx", {}) or {}
    numbering = docx.get("numbering") if isinstance(docx, dict) else None
    return dict(numbering) if isinstance(numbering, dict) else {}


def _chapter_number(chapter) -> int:
    """章号取 `chapter.number`，取不到就按 `id` 里的数字，最后退回 0。

    不在这里「按顺序数第几章」—— 章节可能被配置跳过，
    顺序号会和标题里写死的号对不上。
    """
    raw = getattr(chapter, "number", None)
    if raw is None:
        raw = getattr(chapter, "id", "")
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        digits = "".join(ch for ch in str(raw) if ch.isdigit())
        return int(digits) if digits else 0


def _render_sections(
    sections: list,
    data_dict: dict,
    narratives: dict,
    profile_config: dict,
    numbering,
    nested: bool = False,
) -> str:
    two_pass = numbering is not None and numbering.enabled
    if two_pass:
        numbering.collect_only = True
        for section in sections:
            render_section(data_dict, narratives, section, profile_config)
        numbering.collect_only = False
        numbering.rewind()

    out = ""
    for section in sections:
        rendered = render_section(data_dict, narratives, section, profile_config)
        if nested and rendered.startswith("## "):
            rendered = "#" + rendered
        out += rendered + "\n"
    return out


def build_markdown_content(
    spec,
    output_spec,
    data_dict: dict,
    narratives: dict,
    profile_config: dict | None,
) -> str:
    chapter = spec.chapter(output_spec.chapter_id) if output_spec.chapter_id else None

    profile_config = dict(profile_config or {})
    numbering = TableNumbering(profile_config.get("numbering"))
    # 塞进 profile_config 让 `_render_blocks` 能取到（见 `render_block_title`）
    profile_config["_numbering"] = numbering

    content = ""
    chapter_overviews = (profile_config or {}).get("chapter_overviews", {}) or {}
    if chapter:
        numbering.begin_chapter(_chapter_number(chapter))
        content += _render_sections(
            list(chapter.sections), data_dict, narratives, profile_config, numbering
        )
    else:
        title_renderers = {"daily_title", "report_header"}
        has_title_section = any(
            getattr(sec, "renderer", "") in title_renderers for ch in spec.chapters for sec in ch.sections
        )
        content = "" if has_title_section else "# %s\n\n" % profile_config.get("report_title", "Report")
        emitted = set()
        for ch in spec.chapters:
            cid = getattr(ch, "id", "")
            nested = False
            chapter_summaries = (profile_config or {}).get("chapter_summaries", {}) or {}
            if cid and cid not in emitted and (cid in chapter_overviews or cid in chapter_summaries):
                emitted.add(cid)
                content += "## %s\n\n" % getattr(ch, "title", "")
                if chapter_overviews.get(cid):
                    content += "%s\n\n" % chapter_overviews[cid]
                from terminator.render.renderers import _get_chapter_summary

                summary = _get_chapter_summary(cid, data_dict, profile_config)
                if not summary:
                    from terminator.render.table_section import chapter_summary_items

                    summary = chapter_summary_items(cid, data_dict, profile_config)
                if summary:
                    content += "%s\n\n" % summary
                nested = True
            numbering.begin_chapter(_chapter_number(ch))
            content += _render_sections(
                list(ch.sections), data_dict, narratives, profile_config, numbering, nested
            )
    return content


def _build_filename_vars(data_dict: dict[str, Any]) -> dict[str, str]:
    iso_date = ""
    date_range = data_dict.get("date_range") or ("", "")
    if isinstance(date_range, tuple) and date_range[0]:
        iso_date = str(date_range[0])
    if not iso_date:
        for chapter in (data_dict.get("chapters") or {}).values():
            if isinstance(chapter, dict):
                iso_date = next((str(v["start_date"]) for v in chapter.values() if isinstance(v, dict) and v.get("start_date")), "")
            if iso_date:
                break
    if not iso_date:
        raw = data_dict.get("raw") or {}
        for ch_data in raw.values():
            if isinstance(ch_data, dict):
                for m_val in ch_data.values():
                    if isinstance(m_val, dict) and m_val.get("start_date"):
                        iso_date = str(m_val["start_date"])
                        break
            if iso_date:
                break
    cn_date = _iso_to_cn_date(iso_date)
    return {
        "report_date": cn_date,
        "report_date_iso": iso_date,
        "report_period": report_period_label(data_dict),
    }


def _iso_to_cn_date(iso: str) -> str:
    if not iso or len(iso) < 10:
        return ""
    try:
        from datetime import datetime as _dt

        d = _dt.fromisoformat(iso[:10])
        return f"{d.year}年{d.month}月{d.day}日"
    except (ValueError, TypeError):
        return ""


def _resolve_filename(template: str, vars_: dict[str, str]) -> str:
    try:
        return template.format(**vars_)
    except (KeyError, IndexError):
        return template


def _report_data_to_dict(data) -> dict[str, Any]:
    if isinstance(data, dict):
        return data
    result = {}
    for field_name in dir(data):
        if field_name.startswith("_"):
            continue
        value = getattr(data, field_name, None)
        if callable(value):
            continue
        result[field_name] = value
    return result

