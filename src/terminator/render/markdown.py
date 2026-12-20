from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from terminator.config.profile import load_profile, load_report_spec
from terminator.config.schema import SectionSpec
from terminator.logger import get_logger
from terminator.analysis.metrics._report_month import focus_label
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
    profile_config["_number_display"] = (profile.get("render") or {}).get("number_display")
    profile_config["numbering"] = _numbering_config(profile)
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
    from terminator.render.publication import markdown_layout

    layout = ((profile.get("render") or {}).get("markdown") or {}).get("layout", "report")
    profile_config["_publication"] = True
    for output_spec in spec.markdown_outputs:
        content = build_markdown_content(spec, output_spec, data_dict, narratives, profile_config)
        content = markdown_layout(content, data_dict.get("raw") or {}, layout, period_vars["report_period"]).strip() + "\n"
        content = sanitize_output_protecting_labels(content, banned_words, protected_labels)
        resolved_filename = _resolve_filename(output_spec.filename, filename_vars)
        output_path = output_dir / resolved_filename
        from terminator.render.prose_anchors import finish_text

        output_path.write_text(finish_text(content), encoding="utf-8")
        result[output_spec.key] = output_path
        logger.info("Written: %s" % output_path)

    return result


def _numbering_config(profile: dict) -> dict:
    docx = (profile.get("render", {}) or {}).get("docx", {}) or {}
    numbering = docx.get("numbering") if isinstance(docx, dict) else None
    return dict(numbering) if isinstance(numbering, dict) else {}


def _chapter_number(chapter) -> int:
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
    *,
    numbered_chapter_headings: bool = False,
) -> str:
    chapter = spec.chapter(output_spec.chapter_id) if output_spec.chapter_id else None

    profile_config = dict(profile_config or {})
    numbering = TableNumbering(profile_config.get("numbering"))
    profile_config["_numbering"] = numbering

    content = ""
    from terminator.render.chapter_overview import render_chapter_overview

    chapter_overviews = (profile_config or {}).get("chapter_overviews", {}) or {}
    publication = profile_config.get("_publication")
    focus = focus_label(data_dict)
    if chapter:
        numbering.begin_chapter(_chapter_number(chapter))
        overview = render_chapter_overview(chapter_overviews.get(chapter.id), data_dict, chapter=chapter, display=profile_config.get("_number_display"))
        if publication:
            content += f"# {chapter.title}\n\n"
            if profile_config.get("report_title"):
                content += f"> {profile_config['report_title']}\n\n"
            if overview:
                content += overview + "\n\n"
            from terminator.render.table_section import chapter_summary_items
            caption = chapter_summary_items(chapter.id, data_dict, profile_config)
            if caption:
                content += caption + "\n\n"
        elif overview:
            content += f"# {chapter.title}\n\n{overview}\n\n"
        if focus:
            content += focus + "\n\n"
        content += _render_sections(
            list(chapter.sections), data_dict, narratives, profile_config, numbering
        )
    else:
        title_renderers = {"daily_title", "report_header"}
        has_title_section = any(
            getattr(sec, "renderer", "") in title_renderers for ch in spec.chapters for sec in ch.sections
        )
        content = "" if has_title_section else "# %s\n\n" % profile_config.get("report_title", "Report")
        if focus:
            content += focus + "\n\n"
        emitted = set()
        for ch in spec.chapters:
            cid = getattr(ch, "id", "")
            nested = False
            chapter_summaries = (profile_config or {}).get("chapter_summaries", {}) or {}
            overview = render_chapter_overview(chapter_overviews.get(cid), data_dict, chapter=ch, display=profile_config.get("_number_display"))
            # Word's full report keeps the saved outline independently of its visual preset.
            structural = False
            if numbered_chapter_headings and _chapter_number(ch) > 0 and ch.sections:
                heading = getattr(ch, "heading_title", None)
                structural = bool((ch.title if heading is None else heading).strip())
            show_chapter = (publication or structural) and not any(sec.renderer in title_renderers for sec in ch.sections)
            if len(ch.sections) == 1 and ch.sections[0].title in (ch.title, "本期" + ch.title):
                show_chapter = False
            if cid and cid not in emitted and (show_chapter or overview or cid in chapter_summaries):
                emitted.add(cid)
                content += "## %s\n\n" % getattr(ch, "title", "")
                if overview:
                    content += "%s\n\n" % overview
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

