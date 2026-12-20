from __future__ import annotations

import re
from base64 import b64encode
from datetime import date
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from terminator.config.profile import load_profile, load_render_runtime, load_report_spec
from terminator.logger import get_logger
from terminator.render.chapter_overview import render_chapter_overview
from terminator.render.md_to_html import _e, _md_to_html
from terminator.analysis.metrics._report_month import focus_label
from terminator.render.renderers_core import report_period_label
from terminator.render.sanitize import (
    collect_banned_words,
    collect_label_texts,
    sanitize_output_protecting_labels,
)

_CURRENT_OUTPUT_DIR = None

logger = get_logger()


def render_all_html(
    report_data,
    narratives: dict[str, str],
    output_dir: Path,
    profile_path: str | None = None,
) -> dict[str, Path]:
    from terminator.render.markdown import _numbering_config

    spec = load_report_spec(profile_path)
    profile = load_profile(profile_path)
    runtime = load_render_runtime(profile_path)
    report = profile.get("report", {})
    title = report.get("title") or runtime.content_templates.get("report_title") or "Report"
    data_dict = _report_data_to_dict(report_data)
    banned_words = collect_banned_words(profile)
    protected_labels = collect_label_texts(data_dict)

    output_dir.mkdir(parents=True, exist_ok=True)
    global _CURRENT_OUTPUT_DIR
    _CURRENT_OUTPUT_DIR = output_dir
    filename_vars = _build_filename_vars(data_dict)
    title = _resolve_filename(title, filename_vars)
    result = {}

    for output_spec in spec.html_outputs:
        if output_spec.chapter_id:
            chapters = [c for c in spec.chapters if c.id == output_spec.chapter_id]
            page_id = output_spec.chapter_id
        else:
            chapters = list(spec.chapters)
            page_id = output_spec.key or "index"

        content = _render_page(
            numbering_config=_numbering_config(profile),
            number_display=(profile.get("render") or {}).get("number_display"),
            title=title,
            page_id=page_id,
            chapters=chapters,
            report_data=data_dict,
            narratives=narratives,
            runtime=runtime,
        )
        content = sanitize_output_protecting_labels(content, banned_words, protected_labels)
        content = _embed_metric_charts(
            content, data_dict.get("raw") or {}, output_dir, _theme_primary(profile),
            runtime.content_templates.get("chart_defaults"),
        )
        resolved_filename = _resolve_filename(output_spec.filename, filename_vars)
        output_path = output_dir / resolved_filename
        from terminator.render.prose_anchors import finish_text

        output_path.write_text(finish_text(content), encoding="utf-8")
        result[output_spec.key] = output_path
        logger.info("Written: %s" % output_path)

    return result


def _theme_primary(profile: dict) -> str:
    theme = (profile.get("render", {}) or {}).get("theme") or {}
    color = theme.get("primary_color")
    return str(color).strip() if isinstance(color, str) else ""


def _embed_metric_charts(
    content: str, raw: dict, output_dir: Path, primary_color: str = "", chart_defaults: dict | None = None
) -> str:
    from terminator.render.chart_docx import render_metric_chart
    from terminator.render.publication import data_strip, responsive_ring
    from terminator.render.share_charts import chart_details

    marker = re.compile(r'<div class="chart-placeholder">\[图表\]\s*([^<|]+\|[^<]+)</div>')
    if not marker.search(content):
        return content

    def render(match: re.Match[str]) -> str:
        spec = unescape(match[1])
        fields = spec.split("|")
        label = _e((fields[5] if len(fields) > 5 else "") or fields[0])
        fallback = f'<p class="chart-fallback-note">{label} 暂无可用图表</p>'
        if not re.fullmatch(r"[\w.-]+", fields[0]):
            return fallback
        try:
            path, _ = render_metric_chart(spec, raw, chart_dir, primary_color, chart_defaults)
            if not path:
                return fallback
            image = b64encode(Path(path).read_bytes()).decode("ascii")
        except (OSError, TypeError, ValueError, AttributeError, ImportError):
            logger.exception("Cannot render HTML chart %s", fields[0])
            return fallback
        extra = data_strip(spec, raw)
        details = chart_details(spec, raw)
        if details:
            from terminator.render.md_to_html import _md_to_html

            detail = _md_to_html(chr(10).join(details), in_row=True)
            extra = responsive_ring(spec, raw, primary_color)
            extra += f'<figcaption><details><summary>查看图中数据</summary>{detail}</details></figcaption>'
        kind = fields[4].strip()
        fit = ' data-fit="simple"' if kind in ("line", "area", "bar", "barh", "pie") else ""
        color = next((v[6:] for v in fields[7:] if v.startswith("color=")), "")
        if re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", color):
            fit += f' style="--accent:{color}"'
        return (
            f'<figure class="chart-card"{fit}><img alt="{label}" style="width:100%;height:auto" '
            f'src="data:image/png;base64,{image}">{extra}</figure>'
        )

    with TemporaryDirectory(dir=output_dir) as directory:
        chart_dir = Path(directory)
        return marker.sub(render, content)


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


def _render_page(
    title: str,
    page_id: str,
    chapters: list[Any],
    report_data: dict[str, Any],
    narratives: dict[str, str],
    runtime: Any,
    numbering_config: dict | None = None,
    number_display: dict | None = None,
) -> str:
    pc = dict(runtime.content_templates or {})
    pc["_number_display"] = number_display
    from terminator.render.markdown import _chapter_number
    from terminator.render.table_section import TableNumbering

    numbering = TableNumbering(numbering_config)
    pc["_numbering"] = numbering
    theme = runtime.theme or {}
    nav_links = runtime.nav_links(page_id) or _nav_from_chapters(chapters)
    date_text = _format_config_template(pc.get("report_date_text", ""), report_data, pc)
    total = _daily_total(report_data, pc)
    period = _period_text(report_data, pc)
    subtitle_bits = (
        [date_text]
        if not pc.get("html_show_hero_period", True)
        else [bit for bit in (date_text, period) if bit]
    )

    body_sections = []
    chapter_overviews = pc.get("chapter_overviews", {}) or {}
    emitted = set()
    for chapter in chapters:
        numbering.begin_chapter(_chapter_number(chapter))
        if numbering.enabled:
            numbering.collect_only = True
            for item in chapter.sections:
                if item.renderer == "table_section":
                    _render_section(item, report_data, narratives, pc)
            numbering.collect_only = False
            numbering.rewind()
        for section in chapter.sections:
            if section.renderer == "daily_title":
                continue
            cid = getattr(chapter, "id", "")
            if cid and cid not in emitted:
                emitted.add(cid)
                overview_text = render_chapter_overview(chapter_overviews.get(cid), report_data, chapter=chapter, display=pc.get("_number_display"))
                if not overview_text:
                    from terminator.render.table_section import chapter_summary_items

                    overview_text = chapter_summary_items(cid, report_data, pc)
                if overview_text:
                    body_sections.append(
                        '<section class="chapter-overview"><h1>%s</h1>%s</section>'
                        % (_e(getattr(chapter, "title", "")), "".join(
                            '<p class="overview">%s</p>' % _e(para).replace("\n", "<br>")
                            for para in re.split(r"\n[ \t]*\n", overview_text) if para.strip()
                        ))
                    )
                elif len(chapter.sections) != 1 or section.title not in (chapter.title, "本期" + chapter.title):
                    body_sections.append(
                        '<section class="chapter-overview"><h1>%s</h1></section>'
                        % _e(getattr(chapter, "title", ""))
                    )
                from terminator.render.renderers import _get_chapter_summary

                summary = _get_chapter_summary(cid, report_data, pc)
                if summary:
                    body_sections.append(
                        '<section class="chapter-summary">%s</section>' % _paragraphs(summary)
                    )
            body_sections.append(_render_section(section, report_data, narratives, pc))

    primary = str(theme.get("primary_color") or "#2563eb")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", primary):
        primary = "#2563eb"
    font_family = theme.get(
        "font_family",
        "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif",
    )

    if not re.fullmatch(r"[\w ,'-]+", str(font_family)):
        font_family = "sans-serif"
    if not subtitle_bits and pc.get("html_show_hero_period", True):
        coverage = report_period_label(report_data)
        if coverage:
            subtitle_bits.append("数据覆盖 " + coverage)
    if focus := focus_label(report_data):
        subtitle_bits.insert(0, focus)
    badges = _render_badges("", total, report_data, pc) if pc.get("html_show_hero_badges", True) else ""
    badge_block = '<div class="hero-kicker">%s</div>' % badges if badges else ""
    count_text = str(pc.get("html_total_template", "共 {total} 条")).replace("{total}", str(total)) if total else ""
    footer_meta = _e(" | ".join(bit for bit in (period, count_text) if bit))
    note = str(pc.get("html_footer_note") or "").strip()
    footer_meta_block = (
        "<p>%s</p>" % footer_meta if pc.get("html_show_footer_meta", True) and footer_meta else ""
    )

    edition = theme.get("publication", "journal")
    if edition not in ("journal", "paper", "bulletin", "business", "digest"):
        edition = "journal"
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>{title}</title>
<style>
{css}
</style>
</head>
<body class="{edition}">
<div class="scroll-indicator" id="scrollIndicator"></div>
<header class="hero">
  <div class="shell">
    <div class="dateline"><span>{category}</span><time>生成于 {generated}</time></div>
    {badge_block}
    <h1>{title}</h1>
    {subtitle}
  </div>
</header>
<nav class="sticky-nav" aria-label="报告导航">
  <details open><summary>报告目录</summary>
  <div class="shell nav-container" id="topNav">
    {nav}
  </div></details>
</nav>
<main class="shell main-content">
  {sections}
</main>
<footer class="page-footer">
  <div class="shell">
    <p>{title}</p>
    {footer_meta}
    {footer_note}
  </div>
</footer>
<script>
{script}
</script>
</body>
</html>
""".format(
        title=_e(title),
        css=_css(font_family, primary),
        edition=edition,
        category={"business":"经营分析", "bulletin":"统计公报", "digest":"内部简报"}.get(edition,"分析报告"),
        generated=date.today().isoformat(),
        badge_block=badge_block,
        subtitle=_render_subtitle(subtitle_bits),
        nav=_render_nav(nav_links),
        sections="\n".join(body_sections),
        footer_meta=footer_meta_block,
        footer_note=f"<p>{_e(note)}</p>" if note else "",
        script=_script(),
    )


def _render_section(
    section: Any, report_data: dict[str, Any], narratives: dict[str, str], pc: dict[str, Any]
) -> str:
    renderer = getattr(section, "renderer", "")
    if renderer == "daily_overall":
        inner = _render_daily_overall(section, report_data, narratives, pc)
    elif renderer == "daily_top_problems":
        inner = _render_daily_top_problems(section, report_data, pc)
    elif renderer == "daily_anomaly_actions":
        inner = _render_daily_anomaly_actions(section, report_data, narratives, pc)
    elif renderer == "two_chapter_overall":
        inner = _render_two_chapter_overall(section, report_data, pc)
    elif renderer == "two_chapter_top_items":
        inner = _render_two_chapter_top_items(section, report_data, pc)
    elif renderer == "table_section":
        from terminator.render.markdown import render_section

        body = _md_to_html(render_section(report_data, narratives, section, {**pc, "_output_target": "html"}))
        inner = f'<div class="section-card-body">{body}</div>'
    else:
        inner = _render_generic_section(section, narratives)
    return '<section id="%s" class="section-card">%s</section>' % (_e(getattr(section, "id", "")), inner)


def _render_daily_overall(
    section: Any, report_data: dict[str, Any], narratives: dict[str, str], pc: dict[str, Any]
) -> str:
    top_data = _section_metric_result(report_data, section, pc, "daily_overall_metric_id", "daily_total") or _find_metric_result(report_data, "daily_top_problems")
    items = top_data.get("items", [])
    total = top_data.get("daily_total") or report_data.get("total", 0)
    growth_text = _format_growth(top_data.get("daily_growth_pct"))
    top_issue_text = "、".join(str(item.get("problem", "")) for item in items[:3] if item.get("problem"))
    province_text = _province_text(report_data)
    tpl = pc.get(
        "daily_overall_template",
        "当日记录合计 {total} 条，{growth_text}。主要类别为{top_issue_text}，主要区域为{province_text}。",
    )
    summary = tpl.format(
        total=total,
        growth_text=growth_text,
        top_issue_text=top_issue_text or "暂无明显集中事项",
        province_text=province_text or "暂无区域数据",
    )
    chain_summary = top_data.get("chain_summary", "")
    summary_html = _paragraphs(summary)
    if chain_summary:
        summary_html += _paragraphs(chain_summary)
    cards = [
        ("当日服务数据", total, "metric-card"),
        ("环比变化", growth_text, "metric-card-alt"),
        ("TOP事项数", len(items), "metric-card-success"),
    ]
    cards_html = ""
    if pc.get("html_show_overall_metric_cards", True):
        cards_html = '<div class="metric-grid">%s</div>' % "".join(
            _metric_card(label, value, klass) for label, value, klass in cards
        )
    narrative = narratives.get(getattr(section, "id", ""), "")
    return """
<div class="section-card-header">
  <h2>{title}</h2>
</div>
<div class="section-card-body">
  {cards}
  <div class="insight-box">{summary}</div>
  {narrative}
</div>
""".format(
        title=_e(getattr(section, "title", "")),
        cards=cards_html,
        summary=summary_html,
        narrative=_narrative_block(narrative),
    )


def _render_daily_top_problems(section: Any, report_data: dict[str, Any], pc: dict[str, Any]) -> str:
    data = _section_metric_result(report_data, section, pc, "daily_top_metric_id", "items") or _find_metric_result(report_data, "daily_top_problems")
    items = data.get("items", [])
    max_items = int(pc.get("daily_top_max_items", 5))
    rich = _as_bool(pc.get("daily_top_rich_table", False))
    if not items:
        table = '<p class="empty-text">%s</p>' % _e(pc.get("daily_top_no_data", "暂无高频事项数据。"))
    elif rich:
        rows = []
        for item in items[:max_items]:
            rows.append(
                """
<tr>
  <td class="rank-cell">{rank}</td>
  <td><span class="tag tag-blue">{problem}</span><div class="problem-meta">累计{cumulative}，新增{current}，{share}%</div></td>
  <td>{brief}</td>
  <td>{sub_issues}</td>
  <td>{quotes}</td>
  <td>{optimization}</td>
</tr>
""".format(
                    rank=_e(item.get("rank", "")),
                    problem=_e(item.get("problem", "")),
                    cumulative=_e(item.get("cumulative_count", 0)),
                    current=_e(item.get("current_count", 0)),
                    share=_e(item.get("share_pct", 0)),
                    brief=_e(item.get("brief", "")),
                    sub_issues=_render_sub_issues_html(item.get("sub_issues") or []),
                    quotes=_render_quotes_html(item),
                    optimization=_e(item.get("optimization", "")),
                )
            )
        summary = ""
        if data.get("chain_summary"):
            summary = '<div class="insight-box top-summary"><strong>%s</strong>%s</div>' % (
                _e(pc.get("daily_top_summary_label", "小结")),
                _paragraphs(data.get("chain_summary")),
            )
        table = """
<div class="table-wrap">
<table class="data-table rich-top-table">
  <thead>
    <tr>
      <th>排名</th><th>事项</th><th>事项简述</th><th>事项表现</th><th>原文</th><th>改进建议</th>
    </tr>
  </thead>
  <tbody>{rows}</tbody>
</table>
</div>
{summary}
""".format(rows="".join(rows), summary=summary)
    else:
        rows = []
        for item in items[:max_items]:
            rows.append(
                """
<tr>
  <td class="rank-cell">{rank}</td>
  <td><span class="tag tag-blue">{problem}</span></td>
  <td>{brief}</td>
  <td>{category}</td>
  <td class="num-cell">{cumulative}</td>
  <td class="num-cell emph">{current}</td>
  <td class="num-cell">{share}%</td>
  <td>{optimization}</td>
</tr>
""".format(
                    rank=_e(item.get("rank", "")),
                    problem=_e(item.get("problem", "")),
                    brief=_e(item.get("brief", "")),
                    category=_e(item.get("category", "")),
                    cumulative=_e(item.get("cumulative_count", 0)),
                    current=_e(item.get("current_count", 0)),
                    share=_e(item.get("share_pct", 0)),
                    optimization=_e(item.get("optimization", "")),
                )
            )
        table = """
<div class="table-wrap">
<table class="data-table">
  <thead>
    <tr>
      <th>排名</th><th>事项</th><th>事项简述</th><th>分类</th>
      <th>累计数量</th><th>当日新增</th><th>占比</th><th>改进建议</th>
    </tr>
  </thead>
  <tbody>{rows}</tbody>
</table>
</div>
""".format(rows="".join(rows))

    return """
<div class="section-card-header">
  <h2>{title}</h2>
</div>
<div class="section-card-body">
  {table}
</div>
""".format(title=_e(getattr(section, "title", "")), table=table)


def _render_daily_anomaly_actions(
    section: Any, report_data: dict[str, Any], narratives: dict[str, str], pc: dict[str, Any]
) -> str:
    data = _section_metric_result(report_data, section, pc, "daily_warning_metric_id", "events") or _find_metric_result(report_data, "daily_anomaly_warning")
    events = data.get("events", [])
    params = data.get("params", {})
    window = int(params.get("window_minutes", 30))
    threshold = int(params.get("window_threshold", 10))
    growth = params.get("growth_threshold_pct", 30)
    rule_tpl = pc.get(
        "daily_warning_rule_template",
        "预警规则：{window}分钟内同类事项量达到{threshold}件或当日环比上涨{growth}%及以上。",
    )
    rule = rule_tpl.format(window=window, threshold=threshold, growth=growth)
    event_html = _render_anomaly_events(events, window, pc)
    actions = _render_action_lines(events, pc)
    narrative = narratives.get(getattr(section, "id", ""), "")
    return """
<div class="section-card-header">
  <h2>{title}</h2>
</div>
<div class="section-card-body">
  <div class="rule-box"><strong>预警规则</strong><p>{rule}</p></div>
  <h3>1. 异常数据预警</h3>
  {events}
  <h3>2. 整改落地措施</h3>
  <div class="action-box">{actions}</div>
  {narrative}
</div>
""".format(
        title=_e(getattr(section, "title", "")),
        rule=_e(rule),
        events=event_html,
        actions=actions,
        narrative=_narrative_block(narrative),
    )


def _render_anomaly_events(events: list[dict[str, Any]], window: int, pc: dict[str, Any]) -> str:
    if not events:
        return '<p class="empty-text">%s</p>' % _e(pc.get("daily_warning_no_data", "当日未触发异动预警。"))
    markers = pc.get("daily_warning_event_markers", [])
    cards = []
    for idx, event in enumerate(events, 1):
        reason = event.get("trigger_text") or _warning_reason(event, window, pc)
        marker = markers[idx - 1] if idx - 1 < len(markers) else "%d." % idx
        samples = event.get("samples", [])
        sample_html = ""
        if samples:
            sample_html = "".join(
                "<blockquote>样本原文：%s</blockquote>" % _e(sample) for sample in samples[:3]
            )
        cards.append(
            """
<div class="event-card">
  <div class="event-marker">{marker}</div>
  <div>
    <div class="event-title">{label}</div>
    <div class="event-reason">{reason}</div>
    {sample}
  </div>
</div>
""".format(
                marker=_e(marker),
                label=_e(event.get("problem_manifestation") or event.get("title") or event.get("label", "")),
                reason=_e(reason or "达到预警条件"),
                sample=sample_html,
            )
        )
    return '<div class="event-list">%s</div>' % "".join(cards)


def _render_action_lines(events: list[dict[str, Any]], pc: dict[str, Any]) -> str:
    if not events:
        return "<p>%s</p>" % _e(
            pc.get("daily_action_no_data", "暂无触发预警的记录。")
        )
    labels = "、".join(event.get("label", "") for event in events if event.get("label"))
    action_lines = pc.get("daily_action_lines", [])
    if action_lines:
        return "".join("<p>%s</p>" % _e(line_tpl.format(labels=labels)) for line_tpl in action_lines)
    action_tpl = pc.get(
        "daily_action_template",
        "针对“{labels}”复核异常记录及其来源。",
    )
    return "<p>%s</p>" % _e(action_tpl.format(labels=labels))


def _render_two_chapter_overall(section: Any, report_data: dict[str, Any], pc: dict[str, Any]) -> str:
    data = _find_metric_result(report_data, _section_metric_id(section, pc))
    text = data.get("overall_text") or pc.get("two_chapter_overall_no_data", "暂无数据。")
    allow_html = _as_bool(pc.get("two_chapter_overall_allow_html", False))
    return """
<div class="section-card-header">
  <h2>{title}</h2>
</div>
<div class="section-card-body">
  <div class="insight-box">{text}</div>
</div>
""".format(title=_e(getattr(section, "title", "")), text=_paragraphs(text, allow_html=allow_html))


def _render_two_chapter_top_items(section: Any, report_data: dict[str, Any], pc: dict[str, Any]) -> str:
    data = _find_metric_result(report_data, _section_metric_id(section, pc))
    target_data = (
        _section_metric_result(report_data, section, pc, "two_chapter_target_metric_id", "target_rows")
        or data
    )
    focus_data = (
        _section_metric_result(report_data, section, pc, "two_chapter_focus_metric_id", "focus_rows") or data
    )
    target_rows = target_data.get("target_rows") or target_data.get("rows") or []
    focus_rows = focus_data.get("focus_rows") or focus_data.get("rows") or []

    def _table_html(rows: list[dict[str, Any]], empty_text: str) -> str:
        if not rows:
            return '<p class="empty-text">%s</p>' % _e(empty_text)
        trs = []
        for idx, row in enumerate(rows, 1):
            quotes = row.get("quotes") or []
            quote_html = (
                "".join(
                    '<blockquote class="quote-cell">%s</blockquote>' % _e(str(q)[:180]) for q in quotes[:3]
                )
                if quotes
                else '<span class="empty-text">暂无</span>'
            )
            share_pct = row.get("share_of_type_pct", 0.0)
            trs.append(
                """<tr>
  <td class="num-cell">%s</td>
  <td><span class="tag tag-blue">%s</span></td>
  <td style="max-width: 380px;">%s</td>
  <td class="num-cell">%s</td>
  <td class="num-cell emph">%s</td>
  <td class="num-cell">%.1f%%</td>
  <td>%s</td>
  <td>%s</td>
</tr>"""
                % (
                    idx,
                    _e(row.get("category", "")),
                    row.get("description", ""),
                    row.get("cumulative_count", 0),
                    row.get("current_count", 0),
                    share_pct,
                    _e(row.get("growth_text", "")),
                    quote_html,
                )
            )
        return """<div class="table-wrap">
<table class="data-table">
  <thead><tr><th>序号</th><th>问题</th><th>主要问题</th><th>累计数量</th><th>新增数量</th><th>占比</th><th>环比</th><th>样本原文</th></tr></thead>
  <tbody>%s</tbody>
</table>
</div>""" % "".join(trs)

    target_heading = pc.get("two_chapter_target_heading", "关注类别")
    focus_heading = pc.get("two_chapter_focus_heading", "主要类别")
    target_html = _table_html(target_rows, pc.get("two_chapter_no_target", "暂无关注类别"))
    focus_html = _table_html(focus_rows, pc.get("two_chapter_no_focus", "暂无其他重点类别"))

    return """
<div class="section-card-header">
  <h2>{title}</h2>
</div>
<div class="section-card-body">
  <h3>{focus_heading}</h3>
  {focus_html}
  <h3>{target_heading}</h3>
  {target_html}
</div>
""".format(
        title=_e(getattr(section, "title", "")),
        target_heading=_e(target_heading),
        target_html=target_html,
        focus_heading=_e(focus_heading),
        focus_html=focus_html,
    )


def _render_generic_section(section: Any, narratives: dict[str, str]) -> str:
    text = narratives.get(getattr(section, "id", ""), "")
    if not text:
        text = "暂无数据。"
    return """
<div class="section-card-header"><h2>{title}</h2></div>
<div class="section-card-body">{text}</div>
""".format(title=_e(getattr(section, "title", "")), text=_paragraphs(text))


def _nav_from_chapters(chapters: list[Any]) -> list[dict[str, str]]:
    links = []
    for chapter in chapters:
        for section in chapter.sections:
            if section.renderer == "daily_title":
                continue
            links.append({"href": section.id, "label": section.title})
    return links


def _render_nav(links: list[Any]) -> str:
    items = []
    for idx, link in enumerate(links):
        href = getattr(link, "href", None) if not isinstance(link, dict) else link.get("href")
        label = getattr(link, "label", None) if not isinstance(link, dict) else link.get("label")
        active = " active" if idx == 0 else ""
        items.append(
            '<a class="nav-link%s" data-section="%s" href="#%s">%s</a>'
            % (
                active,
                _e(href or ""),
                _e(href or ""),
                _e(label or href or ""),
            )
        )
    return "".join(items)


def _render_badges(
    period: str, total: int, report_data: dict[str, Any], pc: dict[str, Any] | None = None
) -> str:
    configured = (pc or {}).get("html_hero_badges")
    if configured:
        return "".join("<span>%s</span>" % _e(str(badge)) for badge in configured)

    badges = []
    if period:
        badges.append("数据周期 %s" % period.replace("数据周期：", ""))
    if total:
        badges.append(str((pc or {}).get("html_badge_template", "共 {total} 条")).replace("{total}", str(total)))
    top_data = _find_metric_result(report_data, "daily_top_problems")
    if not top_data.get("daily_growth_pct"):
        top_data = _find_metric_result(report_data, "daily_two_chapter_summary")
    growth = top_data.get("daily_growth_pct")
    if growth is not None:
        badges.append("环比 %s" % _format_growth(growth).replace("环比", ""))
    return "".join("<span>%s</span>" % _e(badge) for badge in badges)


def _render_subtitle(bits: list[str]) -> str:
    if not bits:
        return ""
    return '<p class="hero-subtitle">%s</p>' % _e(" ".join(bits))


def _metric_card(label: str, value: Any, klass: str) -> str:
    return '<div class="%s"><div class="num">%s</div><div class="label">%s</div></div>' % (
        klass,
        _e(value),
        _e(label),
    )


def _narrative_block(text: str) -> str:
    if not text:
        return ""
    return '<div class="narrative-block">%s</div>' % _paragraphs(text)


def _paragraphs(text: str, allow_html: bool = False) -> str:
    parts = [p.strip() for p in str(text or "").splitlines() if p.strip()]
    result = []
    for part in parts:
        part = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", part)
        if allow_html:
            result.append("<p>%s</p>" % part)
        else:
            result.append("<p>%s</p>" % _e(part))
    return "".join(result)


def _province_text(report_data: dict[str, Any]) -> str:
    names = []
    for province in report_data.get("provinces", [])[:4]:
        if isinstance(province, dict):
            name = province.get("name", "")
        else:
            name = getattr(province, "name", "")
        if name:
            names.append(str(name))
    return "、".join(names)


def _daily_total(report_data: dict[str, Any], pc: dict[str, Any] | None = None) -> int:
    top_data = _find_metric_result(report_data, "daily_top_problems")
    if not top_data.get("daily_total"):
        top_data = _find_metric_result(report_data, "daily_two_chapter_summary")
    if not top_data.get("daily_total"):
        top_data = _find_metric_result(report_data, str((pc or {}).get("two_chapter_metric_id", "")))
    if not top_data.get("daily_total"):
        top_data = _find_metric_result(report_data, str((pc or {}).get("report_date_metric_id", "")))
    if not top_data.get("daily_total"):
        top_data = _find_metric_result(report_data, str((pc or {}).get("two_chapter_overall_metric_id", "")))
    return int(top_data.get("daily_total") or report_data.get("total", 0) or 0)


def _period_text(report_data: dict[str, Any], pc: dict[str, Any]) -> str:
    top_data = _find_metric_result(report_data, "daily_top_problems")
    if not top_data.get("start_date"):
        top_data = _find_metric_result(report_data, "daily_two_chapter_summary")
    if not top_data.get("start_date"):
        top_data = _find_metric_result(report_data, str(pc.get("two_chapter_metric_id", "")))
    if not top_data.get("start_date"):
        top_data = _find_metric_result(report_data, str(pc.get("report_date_metric_id", "")))
    if not top_data.get("start_date"):
        top_data = _find_metric_result(report_data, str(pc.get("two_chapter_overall_metric_id", "")))
    start = top_data.get("start_date", "")
    end = top_data.get("end_date", "")
    if not start and report_data.get("date_range"):
        date_range = report_data.get("date_range") or ("", "")
        start = str(date_range[0])[:10] if len(date_range) > 0 else ""
        end = str(date_range[1])[:10] if len(date_range) > 1 else ""
    if start and end:
        return "数据周期：%s 至 %s" % (start, end)
    if start:
        return "数据周期：%s" % start
    return str(pc.get("report_period_text", ""))


def _format_growth(value: Any) -> str:
    if value is None:
        return "环比暂无可比数据"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "环比暂无可比数据"
    if number >= 0:
        return "环比上涨 %.1f%%" % number
    return "环比下降 %.1f%%" % abs(number)


def _format_config_template(
    template: Any, report_data: dict[str, Any], pc: dict[str, Any] | None = None
) -> str:
    text = str(template or "")
    if not text:
        return ""
    top_data = _find_metric_result(report_data, "daily_top_problems")
    if not top_data.get("report_date_cn"):
        top_data = _find_metric_result(report_data, "daily_two_chapter_summary")
    if not top_data.get("report_date_cn"):
        top_data = _find_metric_result(report_data, str((pc or {}).get("two_chapter_metric_id", "")))
    if not top_data.get("report_date_cn"):
        top_data = _find_metric_result(report_data, str((pc or {}).get("report_date_metric_id", "")))
    if not top_data.get("report_date_cn"):
        top_data = _find_metric_result(report_data, str((pc or {}).get("two_chapter_overall_metric_id", "")))
    values = {
        "report_date": top_data.get("report_date", ""),
        "report_date_cn": top_data.get("report_date_cn", ""),
        "start_date": top_data.get("start_date", ""),
        "end_date": top_data.get("end_date", ""),
    }
    try:
        return text.format(**values)
    except (KeyError, ValueError):
        return text


def _find_metric_result(report_data: dict[str, Any], metric_id: str) -> dict[str, Any]:
    raw = report_data.get("raw", {})
    if isinstance(raw, dict):
        for chapter_data in raw.values():
            if isinstance(chapter_data, dict) and isinstance(chapter_data.get(metric_id), dict):
                return chapter_data[metric_id]
    value = report_data.get(metric_id)
    return value if isinstance(value, dict) else {}


def _section_metric_id(section: Any, pc: dict[str, Any] | None = None) -> str:
    configured = (
        (pc or {}).get("two_chapter_metric_id")
        or (pc or {}).get("two_chapter_overall_metric_id")
        or (pc or {}).get("report_date_metric_id")
    )
    if configured:
        return str(configured)
    metrics = getattr(section, "metrics", ()) or ()
    if metrics:
        return str(metrics[0])
    return "daily_two_chapter_summary"


def _section_metric_result(
    report_data: dict[str, Any], section: Any, pc: dict[str, Any], config_key: str, output_key: str
) -> dict[str, Any]:
    configured = pc.get(config_key)
    if configured:
        result = _find_metric_result(report_data, str(configured))
        if result:
            return result
    for metric_id in getattr(section, "metrics", ()) or ():
        result = _find_metric_result(report_data, str(metric_id))
        if not result:
            continue
        if result.get("output_key") == output_key or output_key in result:
            return result
    return {}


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


def _render_sub_issues_html(sub_issues: list[dict[str, Any]]) -> str:
    if not sub_issues:
        return '<span class="empty-text">—</span>'
    items = []
    for issue in sub_issues:
        count = issue.get("count") or 0
        share = issue.get("share_pct") or 0
        meta = "（%s件，%s%%）" % (count, share) if count else ""
        items.append(
            "<li><strong>%s%s</strong><span>%s</span></li>"
            % (
                _e(issue.get("title", "")),
                _e(meta),
                _e(issue.get("description", "")),
            )
        )
    return '<ul class="sub-issue-list">%s</ul>' % "".join(items)


def _render_quotes_html(item: dict[str, Any]) -> str:
    quotes = []
    for issue in item.get("sub_issues") or []:
        quotes.extend(issue.get("quotes") or [])
    if not quotes:
        for sample in item.get("samples") or []:
            text = sample.get("excerpt") or sample.get("summary") or sample.get("content") or ""
            if text:
                quotes.append(text)
    quotes = _unique_text(quotes)[:4]
    if not quotes:
        return '<span class="empty-text">—</span>'
    return "".join(
        '<blockquote class="quote-cell">%s</blockquote>' % _e(str(quote)[:180]) for quote in quotes
    )


def _warning_reason(event: dict[str, Any], window: int, pc: dict[str, Any]) -> str:
    reasons = []
    if event.get("window_peak"):
        reasons.append(
            pc.get("daily_warning_window_reason", "{window}分钟峰值 {peak} 件").format(
                window=window,
                peak=event.get("window_peak"),
            )
        )
    if event.get("growth_pct") is not None:
        reasons.append(
            pc.get("daily_warning_growth_reason", "当日环比上涨 {growth}%").format(
                growth=event.get("growth_pct"),
            )
        )
    return "，".join(reasons)


def _unique_text(values: list[Any]) -> list[str]:
    result = []
    seen = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return bool(value)


def _css(font_family: str, primary: str) -> str:
    return """
* {box-sizing:border-box;margin:0;padding:0}
:root {--accent:%s;--ink:#192d39;--line:#d6dfe2;--wash:color-mix(in srgb,var(--accent) 6%%,white);--paper:white}
body {font:16px/1.8 %s;color:var(--ink);background:var(--paper);font-variant-numeric:tabular-nums}
body.paper {--paper:#fffdf8;--ink:#302f2a;--line:#dfdbd1}
.paper :is(h1,h2,h3){font-family:Georgia,"Source Han Serif SC","SimSun",serif}
.shell {width:min(940px,calc(100%% - 320px));margin-left:max(280px,calc(50%% - 340px));padding-inline:32px}
.scroll-indicator {position:fixed;top:0;left:0;height:3px;background:var(--accent);z-index:60}
.hero {padding:54px 0 0}
.hero .shell {padding-bottom:28px;border-bottom:1px solid var(--line)}
.dateline,.hero-kicker {display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;color:var(--accent);font-size:13px}
.dateline {border-top:4px solid var(--accent);padding:12px 0 24px;letter-spacing:.08em;font-weight:600}
.dateline time {color:#566670;letter-spacing:0;font-weight:400}
.hero h1 {font-size:clamp(26px,3vw,42px);line-height:1.4;letter-spacing:.015em;overflow-wrap:anywhere}
.hero-subtitle {margin-top:12px;color:#596974}
.sticky-nav {position:fixed;top:52px;left:max(18px,calc(50%% - 615px));width:230px;z-index:5;background:var(--paper);border-right:1px solid var(--line)}
.sticky-nav summary {padding:6px 14px;font-weight:bold;cursor:pointer;color:var(--accent)}
.nav-container {position:relative;max-height:calc(100vh - 122px);overflow:auto;scrollbar-width:thin;margin:10px 0 0;width:auto;padding:0 12px 0 0}
.nav-link {display:block;padding:6px 12px;border-left:2px solid transparent;color:#4e606a;text-decoration:none;font-size:14px;line-height:1.55}
.nav-link:hover,.nav-link.active {background:var(--wash);border-color:var(--accent);color:var(--accent)}
.nav-link.active {font-weight:600}
.main-content {padding-block:8px 40px}
.chart-card { margin-bottom: 20px; }
.chart-card .chart-container { width: 100%% !important; height: 420px !important; }
.region-layout { display: flex; flex-direction: column; gap: 4px; }
.region-map-row { display: flex; gap: 20px; flex-wrap: wrap; margin: 0 0 12px 0; }
.region-map-item { flex: 1 1 55%%; min-width: 320px; }
.region-map-item > div { margin-bottom: 8px; }
.region-table-item { flex: 0 0 420px; min-width: 360px; display: flex; flex-direction: column; align-items: stretch; padding-top: 6px; }
.region-bottom-chart { margin-top: 4px; }
.region-bottom-chart .chart-container { width: 100%% !important; height: 480px !important; }
.region-table-title { font-size: 16px; font-weight: 700; color: #1e293b; margin: 0 0 8px 0; text-align: center; white-space: nowrap; }
.category-layout { display: flex; gap: 20px; align-items: stretch; margin-bottom: 20px; }
.category-layout .category-chart { flex: 1 1 45%%; min-width: 320px; display: flex; flex-direction: column; }
.category-layout .category-chart .chart-card { margin-bottom: 0; flex: 1; display: flex; flex-direction: column; }
.category-layout .category-chart .chart-container { height: 100%% !important; width: 100%% !important; }
.category-layout .category-table { flex: 0 0 45%%; min-width: 320px; }
.category-layout .category-table table { width: 100%%; height: 100%%; }
/* 旧布局类名已废弃，改用 region-dist-layout/row/map/table/full */

.overview-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; margin: 16px 0; }
.overview-grid-item { min-width: 0; }
.top5-table { width: 100%%; border-collapse: collapse; font-size: 14px; border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,.08); table-layout: fixed; }
.top5-table th { background: #f1f5f9; color: #475569; padding: 10px 8px; text-align: center; font-weight: 600; border-bottom: 2px solid #e2e8f0; }
.top5-table td { padding: 9px 8px; text-align: center; border-bottom: 1px solid #eef2f6; white-space: normal; font-size: 14px; word-break: break-word; }
.top5-table th:nth-child(1), .top5-table td:nth-child(1) { width: 12%%; }
.top5-table th:nth-child(2), .top5-table td:nth-child(2) { width: 28%%; }
/* 分类标签 */
.tag-biz { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; background:#dbeafe; color:#1e40af; font-weight:500; white-space:nowrap; }
.tag-usage { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; background:#d1fae5; color:#065f46; font-weight:500; white-space:nowrap; }
.tag-content { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; background:#e9d5ff; color:#6b21a8; font-weight:500; white-space:nowrap; }
.tag-marketing { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; background:#fef3c7; color:#92400e; font-weight:500; white-space:nowrap; }
.tag-gray { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; background:#f3f4f6; color:#374151; font-weight:500; white-space:nowrap; }
/* 模块化卡片 */
.sample-cards-grid { display:grid; grid-template-columns:1fr 1fr; gap:16px; margin:16px 0; }
.event-day-card { background:#fff; border:1px solid #e5e7eb; border-radius:12px; border-left:4px solid #2563eb; padding:16px; }
.event-day-card h4 { margin:0 0 8px; font-size:15px; }
.sample-text { background:#f8fafc; border-left:3px solid #cbd5e1; padding:10px; margin-top:8px; font-size:13px; color:#475569; border-radius:0 6px 6px 0; }
/* 优先级标签 */
.priority { display:inline-block; padding:2px 10px; border-radius:999px; font-size:12px; font-weight:500; }
.priority-urgent { background:#fee2e2; color:#991b1b; border:1px solid #fca5a5; }
.priority-high { background:#fef3c7; color:#92400e; border:1px solid #fcd34d; }
.priority-normal { background:#dbeafe; color:#1e40af; border:1px solid #93c5fd; }
.top5-table th:nth-child(3), .top5-table td:nth-child(3) { width: 30%%; }
.top5-table th:nth-child(4), .top5-table td:nth-child(4) { width: 30%%; }
.region-table-title { font-size: 16px; font-weight: 700; color: #1e293b; margin: 0 0 8px 0; text-align: center; white-space: normal; word-break: break-word; }
.chart-empty { padding: 20px; text-align: center; color: #94a3b8; }
.section-card {
  background: #fff; border-radius: 12px; box-shadow: 0 1px 3px rgba(15,23,42,.10);
  overflow: hidden; margin-bottom: 36px; border: 1px solid #e5e7eb;
}
.section-card-header {
  padding: 22px 28px; border-bottom: 1px solid #e2e8f0;
  background: var(--wash);
}
.section-card-header h2 { font-size: 22px; color: #0f172a; font-weight: 760; }
.section-card-body { padding: 26px 28px 32px; }
.section-card-header + .section-card-body > h3:first-child { display: none; }
.metric-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 14px; margin-bottom: 20px;
}
.metric-card, .metric-card-alt, .metric-card-success {
  color: #fff; border-radius: 12px; padding: 18px 20px;
  min-height: 104px; display: flex; flex-direction: column; justify-content: center;
}
.metric-card { background: var(--wash); }
.metric-card-alt { background: var(--wash); }
.metric-card-success { background: var(--wash); }
.num { font-size: 30px; line-height: 1.15; font-weight: 780; overflow-wrap: anywhere; }
.label { font-size: 13px; opacity: .9; margin-top: 6px; }
.insight-box, .rule-box, .action-box {
  border-radius: 10px; padding: 16px 18px; margin: 14px 0;
  background: #eff6ff; border-left: 4px solid %s; color: #334155;
}
.rule-box { background: #f8fafc; border-left-color: #64748b; }
.action-box { background: #ecfdf5; border-left-color: #10b981; }
.insight-box p, .rule-box p, .action-box p, .narrative-block p { margin: 6px 0; }
h3 { font-size: 17px; color: #0f172a; margin: 22px 0 12px; }
.table-wrap { overflow-x: auto; border: 1px solid #e2e8f0; border-radius: 10px; margin-bottom: 20px; }
.block-row {
  display: flex;
  flex-wrap: wrap;
  gap: 20px;
  align-items: flex-start;
  margin: 18px 0 22px;
}
.block-row-cell {
  flex: var(--block-grow, 1) 1 0px;
  min-width: min(100%%, var(--block-min, 140px));
  max-width: 100%%;
  overflow-wrap: anywhere;
}
.block-row-cell > p:first-child {margin-top:0}
.block-row-cell .chart-card {margin:8px 0}
.block-row-cell .chart-card img {object-fit:contain}
.block-row-cell.is-kpi {padding:12px 16px;box-sizing:border-box;border:1px solid var(--line);border-radius:8px}
.block-row-cell.is-kpi p {margin:3px 0;font-size:14px;line-height:1.45}
.block-row-cell.is-kpi p:nth-child(2) strong {display:block;color:var(--accent);font-size:23px}
.row-table-scroll { overflow-x: auto; max-width: 100%%; }
.block-row-cell > :last-child { margin-bottom: 0; }
.chapter-summary { background: #fff; border-radius: 12px; box-shadow: 0 1px 3px rgba(15,23,42,.10); padding: 22px 28px; margin-bottom: 36px; border: 1px solid #e5e7eb; font-size: 14px; line-height: 1.7; }
table.data-table { width: 100%%; border-collapse: collapse; font-size: 14px; }
table.data-table th {
  background: #f8fafc; color: #475569; text-align: left; padding: 12px 14px;
  border-bottom: 1px solid #e2e8f0; font-weight: 700;
}
table.data-table td { padding: 12px 16px; border-bottom: 1px solid #f1f5f9; vertical-align: top; word-break: break-word; }
table.data-table tr:hover { background: #f8fafc; }
.data-bar-track { position: relative; min-width: 5.5rem; text-align: right; padding: 2px 4px; }
.data-bar-zero, .data-bar-fill { position: absolute; top: 0; bottom: 0; pointer-events: none; }
.data-bar-zero { z-index: 1; border-left: 1px solid #64748b; }
.data-bar-fill { background: #dce4ff; }
.data-bar-fill.is-negative { background: #fce1e1; }
.data-bar-value { position: relative; z-index: 2; font-variant-numeric: tabular-nums; }
.data-mark { display: inline-block; margin-inline-start: .3em; padding: 0 .3em;
  border-radius: 3px; font-size: .86em; white-space: nowrap; color: #273346; background: #e9edf2; }
.data-mark.is-bad { background: #fce1e1; color: #792720; }
.data-mark.is-good { background: #dff2e6; color: #163e2a; }
.table-spark { display: inline-flex; align-items: center; gap: 6px; font-variant-numeric: tabular-nums; }
.table-spark svg { width: 84px; height: 24px; flex: 0 1 84px; overflow: visible; }
.table-spark polyline { fill: none; stroke: #4f46e5; stroke-width: 1.8; }
.table-spark circle { fill: #4f46e5; }
.rank-cell { font-weight: 760; color: #1d4ed8; }
.num-cell { text-align: right; white-space: nowrap; }
.num-cell.emph { color: #dc2626; font-weight: 760; }
.rich-top-table { min-width: 760px; }
.rich-top-table th:nth-child(1), .rich-top-table td:nth-child(1) { width: 54px; }
.rich-top-table th:nth-child(2), .rich-top-table td:nth-child(2) { width: 170px; }
.rich-top-table th:nth-child(3), .rich-top-table td:nth-child(3) { width: 220px; }
.rich-top-table th:nth-child(4), .rich-top-table td:nth-child(4) { width: 310px; }
.rich-top-table th:nth-child(5), .rich-top-table td:nth-child(5) { width: 260px; }
.rich-top-table th:nth-child(6), .rich-top-table td:nth-child(6) { width: 220px; }
.problem-meta { margin-top: 8px; color: #dc2626; font-size: 12px; font-weight: 700; }
.sub-issue-list { margin: 0; padding-left: 16px; display: grid; gap: 8px; }
.sub-issue-list li strong { display: block; color: #0f172a; }
.sub-issue-list li span { display: block; color: #475569; }
.quote-cell { margin: 0 0 8px; padding-left: 10px; border-left: 3px solid #bfdbfe; color: #475569; }
.top-summary { margin-top: 18px; }
.tag {
  display: inline-block; padding: 3px 10px; border-radius: 999px;
  font-size: 12px; font-weight: 650; white-space: nowrap;
}
.tag-blue { background: #dbeafe; color: #1e40af; }
.event-list { display: grid; gap: 12px; }
.event-card {
  display: grid; grid-template-columns: 38px 1fr; gap: 12px;
  background: #fff7ed; border: 1px solid #fed7aa; border-left: 4px solid #f97316;
  border-radius: 10px; padding: 14px 16px;
}
.event-marker {
  width: 30px; height: 30px; border-radius: 8px; background: #f97316; color: #fff;
  display: flex; align-items: center; justify-content: center; font-weight: 760;
}
.event-title { font-weight: 760; color: #9a3412; margin-bottom: 4px; }
.event-reason { color: #7c2d12; font-size: 14px; }
blockquote { margin-top: 8px; padding-left: 12px; border-left: 3px solid #fdba74; color: #7c2d12; }
.empty-text { color: #64748b; }
.narrative-block { margin-top: 16px; padding-top: 14px; border-top: 1px dashed #cbd5e1; color: #475569; }
.page-footer { background: #1e293b; color: #cbd5e1; padding: 24px 0; text-align: center; font-size: 13px; }
.page-footer p + p { margin-top: 4px; color: #94a3b8; }
@media (max-width: 860px) {
  .region-map-row { flex-direction: column; }
  .region-map-item, .region-table-item { flex: 1 1 100%%; min-width: 0; }
  .chart-card .chart-container { height: 380px !important; }
}
@media (max-width: 768px) {
  .shell { padding-left: 16px; padding-right: 16px; }
  .hero { padding: 34px 0 26px; }
  .hero h1 { font-size: 26px; }
  .section-card-header, .section-card-body { padding-left: 18px; padding-right: 18px; }
  .metric-grid { grid-template-columns: 1fr; }
  .chart-card .chart-container { height: 320px !important; }
}
""" % (primary, font_family, primary) + _PUBLICATION


def _script() -> str:
    return """
(function() {
  document.querySelectorAll('.section-card-body > table.data-table').forEach(function(table) {
    var wrap = document.createElement('div');
    wrap.className = 'publication-scroll';
    wrap.tabIndex = 0;
    table.parentNode.insertBefore(wrap,table);
    wrap.appendChild(table);
    table.style.minWidth = Math.max(0,table.querySelectorAll('col').length * 96) + 'px';
  });
  document.querySelectorAll('.data-table td').forEach(function(cell){
    if (/^[+−-]?[0-9,.]+%?$/.test(cell.textContent.trim())) cell.classList.add('numeric');
  });
  document.querySelectorAll('.vector g').forEach(function(mark) {
    var caption = mark.closest('figure').querySelector('summary');
    function show() {caption.textContent = mark.getAttribute('aria-label');}
    function hide() {caption.textContent = '查看图中数据';}
    mark.addEventListener('mouseenter',show);
    mark.addEventListener('focus',show);
    mark.addEventListener('mouseleave',hide);
    mark.addEventListener('blur',hide);
  });
  var scrollIndicator = document.getElementById('scrollIndicator');
  var navLinks = Array.prototype.slice.call(document.querySelectorAll('.nav-link'));
  var sections = navLinks.map(function(link) {
    var sectionId = link.getAttribute('data-section');
    var el = sectionId ? document.getElementById(sectionId) : null;
    return el ? { el: el, link: link } : null;
  }).filter(Boolean);

  function updateScrollIndicator() {
    var scrollTop = window.pageYOffset || document.documentElement.scrollTop;
    var docHeight = document.documentElement.scrollHeight - window.innerHeight;
    var scrollPercent = docHeight > 0 ? Math.min((scrollTop / docHeight) * 100, 100) : 0;
    scrollIndicator.style.width = scrollPercent + '%';
    var current = sections[0];
    sections.forEach(function(section) {
      if (section.el.getBoundingClientRect().top <= 120) current = section;
    });
    navLinks.forEach(function(link) { link.classList.remove('active'); });
    if (current) {
      current.link.classList.add('active');
      var box = current.link.parentElement;
      var y = current.link.offsetTop;
      if (y < box.scrollTop || y + current.link.offsetHeight > box.scrollTop + box.clientHeight)
        box.scrollTop = y - box.clientHeight / 2;
    }
  }

  navLinks.forEach(function(link) {
    link.addEventListener('click', function(e) {
      var sectionId = link.getAttribute('data-section');
      var target = sectionId ? document.getElementById(sectionId) : null;
      if (!target) return;
      e.preventDefault();
      var nav = document.querySelector('.sticky-nav');
      var narrow = window.matchMedia('(max-width: 1100px)').matches;
      if (narrow && nav) nav.querySelector('details').open = false;
      var offset = narrow ? 60 : 20;
      var top = target.getBoundingClientRect().top + window.pageYOffset - offset;
      window.scrollTo({ top: top, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    });
  });

  var toc = document.querySelector('.sticky-nav details');
  var mobile = window.matchMedia('(max-width: 1100px)');
  function foldMenu() { toc.open = !mobile.matches; }
  foldMenu();
  mobile.addEventListener('change',foldMenu);
  window.addEventListener('scroll', updateScrollIndicator, { passive: true });
  updateScrollIndicator();
})();
"""

_PUBLICATION = """
.main-content :is(.section-card,.chapter-overview,.chapter-summary,.section-card-header,.chart-card) {
  border:0;border-radius:0;box-shadow:none;background:transparent;color:var(--ink);margin:0;overflow:visible
}
.main-content .chapter-overview {margin:40px 0 6px;padding:22px 0 0;border-top:2px solid var(--accent)}
.chapter-overview h1 {font-size:26px;line-height:1.4;color:var(--ink)}
.main-content .overview {font-size:17px;color:var(--accent);font-weight:500;margin:12px 0}
.main-content .section-card {border-bottom:1px solid var(--line);padding:0}
.main-content .section-card:has(+.chapter-overview) {border-bottom:0}
.main-content .section-card-header {padding:24px 0 0}
.main-content .section-card-body {padding:22px 0 30px;overflow-wrap:anywhere}
.section-card-body > h3 {font-size:21px;font-weight:650;color:var(--ink);margin-bottom:16px}
.main-content p {max-width:46em;margin:10px 0;line-height:1.95}
.main-content .section-card:first-child .section-card-body {font-size:17px}
.main-content .section-card:first-child h3 {color:var(--accent)}
.main-content .section-card:first-child p:first-of-type {font-weight:550}
.main-content :is(.metric-card,.metric-card-alt,.metric-card-success){color:var(--accent);border-radius:0;border-top:2px solid var(--accent)}
.main-content :is(.insight-box,.rule-box,.action-box){background:var(--wash);border-color:var(--accent);border-radius:0}
.main-content .chart-card {margin:16px auto 26px;max-width:780px;break-inside:avoid}
.chart-card img {display:block;max-width:100%;height:auto}
.block-row {gap:clamp(12px,2vw,20px)}
.block-row-cell:has(> .chart-card[data-fit], > .chart-card .report-ring):not(:has(> .row-table-scroll, > .publication-scroll)) {
  min-width:min(100%,200px)
}
.block-row-cell:has(> .chart-card .report-ring) {min-width:min(100%,184px)}
.block-row-cell.is-kpi {min-width:min(100%,140px)}
.main-content .block-row-cell .chart-card {margin:10px 0;max-width:none}
.chart-card {container-type:inline-size}
.report-ring,.report-bars,.report-area {display:none}
@media screen {
  .chart-card:has(.report-ring,.report-bars,.report-area) > img {display:none}
  .report-area {display:block;position:relative;height:clamp(140px,43cqw,265px);margin:38px 19px 56px;color:var(--accent);background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='1' height='1' viewBox='0 0 1 1' preserveAspectRatio='none'%3E%3Cpath vector-effect='non-scaling-stroke' stroke='%23dae3e9' d='M0 .5h1'/%3E%3C/svg%3E") 0 100% / 100% 25%}
  .report-area svg {width:100%;height:100%;display:block}
  .report-area > small {position:absolute;left:0;top:calc(100% + 24px);font-size:11px}
  .report-area span {position:absolute;inset-block:0;width:1px;font-size:clamp(11px,3.2cqw,14px)}
  .report-area span:before,.report-area b,.report-area span small {position:absolute;left:0;transform:translateX(-50%);white-space:nowrap}
  .report-area span:before {content:"";top:calc(var(--val) - 3px);width:6px;height:6px;background:var(--accent);border-radius:50%}
  .report-area b {bottom:calc(100% - var(--val) + 4px)}
  .report-area span small {top:calc(100% + 6px);color:var(--ink);font-size:inherit}
  .report-area span:is(:hover,:focus-visible) {background:var(--line)}
  .report-ring {display:grid;justify-items:center;gap:12px;color:var(--ink)}
  .report-ring > div:first-child {width:clamp(128px,54cqw,200px);max-width:100%;aspect-ratio:1;border-radius:50%;display:grid;place-items:center}
  .report-ring > div:first-child span {display:grid;align-content:center;text-align:center;width:67%;height:67%;background:var(--paper);border-radius:50%;font-size:12px;line-height:1.3}
  .report-ring b {font-size:clamp(14px,5cqw,20px);overflow-wrap:anywhere}
  .report-ring > div:last-child {display:flex;flex-wrap:wrap;justify-content:center;gap:3px 12px;font-size:12px}
  .report-ring > div:last-child span::before {content:"";display:inline-block;width:9px;height:9px;border-radius:2px;background:var(--key);margin-right:5px}
  .report-bars {display:flex;gap:2%;height:clamp(150px,45cqw,270px);margin:34px 0 52px;border-bottom:1px solid var(--line);background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='1' height='1' viewBox='0 0 1 1' preserveAspectRatio='none'%3E%3Cpath vector-effect='non-scaling-stroke' stroke='%23dae3e9' d='M0 .5h1'/%3E%3C/svg%3E") 0 100% / 100% 25%}
  .bar-slot {position:relative;display:flex;align-items:end;justify-content:center;flex:1;min-width:0}
  .bar-slot span {display:block;width:58%;max-width:62px;background:var(--accent);border-radius:3px 3px 0 0;position:relative}
  .bar-slot b,.bar-slot small {position:absolute;left:50%;transform:translateX(-50%);font-size:clamp(11px,3cqw,14px);line-height:1.35;text-align:center}
  .bar-slot b {bottom:calc(100% + 5px);white-space:nowrap}
  .bar-slot small {top:calc(100% + 8px);width:100%;overflow-wrap:anywhere}
  .bar-slot:is(:hover,:focus-visible) span {background:var(--ink)}
  @container (max-width: 540px) {
    .chart-card .vector {display:none}
    .chart-card .vector + figcaption {margin-top:4px}
  }
}
.vector {overflow:auto;color:var(--accent)}
@container (min-width: 541px) { .chart-card:has(.vector) img {display:none} }
.vector svg {display:block;width:100%;font:13px system-ui,sans-serif}
.vector text {fill:var(--ink)}
.vector g:hover,.vector g:focus {color:var(--ink)}
.vector g:hover text,.vector g:focus text {fill:var(--accent);font-weight:700}
.chart-card summary {color:var(--accent);cursor:pointer;font-size:13px;padding:6px 0}
.chart-card figcaption ul {list-style:none;display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:4px}
.chart-card li {display:flex;gap:8px;justify-content:space-between;padding:4px 10px;background:var(--wash);font-size:13px}
.chart-card li:hover,.chart-card li:focus {outline:1px solid var(--accent)}
.main-content table.data-table {margin:0;font-size:14px;line-height:1.55}
.main-content table.data-table :is(th,td) {padding:10px 12px;border-bottom:1px solid var(--line);overflow-wrap:anywhere;color:var(--ink)}
.main-content table.data-table th {background:var(--wash);border-top:1px solid var(--accent);color:var(--accent)}
.main-content table.data-table tr:nth-child(even) td {background:color-mix(in srgb,var(--accent) 2.7%,var(--paper))}
.main-content table.data-table tr:hover td {background:var(--wash)}
.main-content table.data-table .numeric {text-align:right;white-space:nowrap}
.publication-scroll {max-width:100%;overflow:auto;margin:14px 0 22px}
.page-footer {background:var(--wash);color:var(--ink);padding:24px 0;font-size:13px}
.page-footer p + p {color:var(--ink)}
body.bulletin {--ink:#181818;--line:#aaa;--wash:#f5f5f5;--accent:#202020;font-family:"SimSun","Songti SC",serif}
.bulletin .hero .shell {text-align:center;border-bottom:3px double var(--ink)}
.bulletin .hero h1 {font-family:"STZhongsong","SimSun",serif;font-weight:500;font-size:clamp(25px,2.4vw,36px)}
.bulletin .dateline {border-top:0;color:#444;letter-spacing:.12em}
.bulletin .hero-subtitle {font-size:15px;color:#444}
.bulletin .chapter-overview {border:0;padding-top:0}
.bulletin .main-content p {text-indent:2em;text-align:justify}
.bulletin .main-content h1 {font:600 23px/1.6 "SimHei",sans-serif}
.bulletin .main-content h3 {font-family:"KaiTi",serif}
.bulletin .main-content table.data-table th {border-bottom:1px solid var(--ink);background:transparent}
.bulletin .main-content table.data-table td {border:0;background:transparent}
.bulletin .main-content table.data-table tr:last-child td {border-bottom:1px solid var(--ink)}
.business {--accent:#265370;--wash:#eef4f7;--ink:#152d40}
.business .hero {background:#18354a;padding:32px 0 12px;color:white}
.business .hero .shell {border:0}
.business .hero :is(.dateline,time,.hero-subtitle) {color:#d5e6ef;border-color:#96becf}
.business .hero h1 {font-size:clamp(24px,2.6vw,36px)}
.business .main-content .chapter-overview {border:0;border-left:5px solid var(--accent);padding:12px 18px;background:var(--wash)}
.business .main-content .overview {margin:4px 0 0}
.business .main-content table.data-table th {color:white;background:var(--accent)}
.business .section-card:first-child p:first-of-type {padding:14px 20px;background:var(--wash);border-left:3px solid var(--accent)}
.business .sticky-nav {top:24px;max-height:calc(100vh - 48px);padding:12px 0;border:1px solid var(--line)}
.digest {font-size:14px;line-height:1.6}
.digest .hero {padding-top:22px}
.digest .hero h1 {font-size:27px}
.digest .dateline {padding-bottom:10px}
.digest .hero .shell {padding-bottom:12px}
.digest .shell {width:min(100%,1080px);margin:auto}
.digest .sticky-nav {position:static;width:min(100%,1080px);margin:auto;padding-inline:16px;border:0}
.digest .nav-container {columns:3;max-height:none;overflow:visible}
.digest .nav-link {break-inside:avoid;font-size:13px;padding:3px 8px}
.digest .main-content .section-card-body {padding:14px 0}
.digest .main-content .chapter-overview {margin-top:15px;padding-top:10px}
.digest .main-content :is(h1,h3) {font-size:18px;margin:4px 0}
.digest .main-content p {max-width:68em;line-height:1.7}
.digest .main-content table.data-table :is(th,td) {font-size:13px;padding:5px 9px}
@media(max-width:1100px){
  .business .sticky-nav {top:0;padding:0}
  .digest .nav-container {columns:1}
}
@media(max-width:1100px){
  .shell {margin:0 auto;padding-inline:clamp(18px,5vw,42px);width:100%}
  .hero {padding:22px 0 0}
  .hero h1 {font-size:26px}
  .sticky-nav {position:sticky;top:0;width:100%;border:0;border-bottom:1px solid var(--line)}
  .nav-container {max-height:52vh}
  .chapter-overview h1 {font-size:23px}
}
@media print{
  @page {margin:18mm}
  .business .hero,.business .hero :is(.dateline,time,.hero-subtitle),.business .main-content table.data-table th {color:#222;background:white}
  .sticky-nav,.scroll-indicator,.chart-card figcaption,.page-footer {display:none}
  .shell {width:100%;padding:0;margin:0}
  .hero {padding:0}
  .main-content :is(h1,h2,h3,thead) {break-after:avoid}
  .main-content tr {break-inside:avoid}
  .main-content thead {display:table-header-group}
  .main-content table.data-table {min-width:0!important;width:100%;font-size:9pt}
  .main-content table.data-table :is(td,th) {white-space:normal;padding:4pt}
  .publication-scroll,.row-table-scroll {overflow:visible}
  .block-row {display:block}
  .chart-card .vector {display:none}
  .chart-card:has(.vector) img {display:block}
  .chart-card img {max-height:65vh;object-fit:contain}
}
"""
