from __future__ import annotations

import json
import re
from typing import Any

from terminator.logger import get_logger

logger = get_logger()

def _find_narrative_key(narratives: dict, section_id: str) -> str:
    if section_id in narratives:
        return section_id
    for key in narratives:
        if key.endswith("_%s" % section_id):
            return key
    for key in sorted(narratives.keys()):
        if key.startswith("ch") and "_" not in key:
            return key
    return section_id


def _get_attr(section, attr: str, default=""):
    if section is None:
        return default
    if isinstance(section, dict):
        return section.get(attr, default)
    return getattr(section, attr, default)


def render_generic_summary(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    title = _get_attr(section, "title", "")
    section_id = _get_attr(section, "id", "")
    narrative_key = _find_narrative_key(narratives, section_id)
    narrative = narratives.get(narrative_key, "")

    lines = ["## %s" % title, ""]
    if narrative:
        lines.append(narrative)
    else:
        pc = profile_config or {}
        lines.append(pc.get("generic_no_data", "暂无数据。"))
    lines.append("")
    return "\n".join(lines)


def render_report_header(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    total = report_data.get("total", 0)
    date_range = report_data.get("date_range", ("", ""))
    tertiary_dist = report_data.get("l2_dist", {})

    pc = profile_config or {}
    title = pc.get("report_title", "")

    sorted_labels = sorted(tertiary_dist.items(), key=lambda x: x[1], reverse=True)
    top_n = int(pc.get("header_top_n", 3))
    top = sorted_labels[:top_n]
    sep = pc.get("header_top_separator", "、")
    top_text = sep.join("%s %d" % (l, c) for l, c in top)
    top_total = sum(c for _, c in top)
    top_pct = round(top_total / total * 100, 1) if total > 0 else 0

    start = str(date_range[0])[:10] if len(date_range) > 0 and date_range[0] else ""
    end = str(date_range[1])[:10] if len(date_range) > 1 and date_range[1] else ""
    date_fmt = pc.get("header_date_format", "({start}~{end})")
    date_str = date_fmt.format(start=start, end=end) if start and end else "(%s)" % start if start else ""

    lines = ["# %s%s" % (title, date_str), ""]

    header_lines = pc.get("header_lines", [])
    for tpl in header_lines:
        lines.append(
            tpl.format(
                total=total,
                top_text=top_text,
                top_total=top_total,
                top_pct=top_pct,
                top_n=top_n,
                start=start,
                end=end,
            )
        )

    lines.append("")
    lines.append("---")
    return "\n".join(lines)


def render_section_overview(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    total = report_data.get("total", 0)
    date_range = report_data.get("date_range", ("", ""))
    daily_counts = report_data.get("daily_counts", {})
    tertiary_dist = report_data.get("l2_dist", {})

    title = _get_attr(section, "title", "")
    section_id = _get_attr(section, "id", "")
    narrative_key = _find_narrative_key(narratives, section_id)
    narrative = narratives.get(narrative_key, "")

    pc = profile_config or {}
    lines = ["## %s" % title, ""]

    if narrative and len(narrative) > 20:
        lines.append(narrative)
    else:
        start = str(date_range[0])[:10] if len(date_range) > 0 and date_range[0] else ""
        end = str(date_range[1])[:10] if len(date_range) > 1 and date_range[1] else ""
        num_days = len(daily_counts)
        daily_avg = round(total / num_days, 0) if num_days > 0 else 0

        sorted_tertiary = sorted(tertiary_dist.items(), key=lambda x: x[1], reverse=True)
        top_n = int(pc.get("overview_top_n", 3))
        top = sorted_tertiary[:top_n]
        top_total = sum(c for _, c in top)
        top_pct = round(top_total / total * 100, 1) if total > 0 else 0
        top_sep = pc.get("overview_top_separator", "、")
        top_desc = top_sep.join('"%s"（%d 条）' % (l, c) for l, c in top)

        summary_tpl = pc.get(
            "overview_summary_template",
            "{start}~{end}共{num_days}个完整自然日，服务数据 {total} 条（日均 {daily_avg} 条）。",
        )
        lines.append(
            summary_tpl.format(start=start, end=end, num_days=num_days, total=total, daily_avg=int(daily_avg))
        )

        if top:
            top_tpl = pc.get(
                "overview_top_template",
                "本周期记录主要集中在{top_desc}，合计 {top_total} 条，占总记录数的 {top_pct}%。",
            )
            lines.append(top_tpl.format(top_desc=top_desc, top_total=top_total, top_pct=top_pct))

    lines.append("")
    lines.append("---")
    return "\n".join(lines)


def render_warning_table(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    warning_data = _section_metric_result(report_data, section, profile_config or {}, "warning_metric_id", "events")
    title = _get_attr(section, "title", "")
    section_id = _get_attr(section, "id", "")
    pc = profile_config or {}

    if not warning_data:
        return "## %s\n\n%s\n" % (title, pc.get("warning_no_data", "暂无预警数据。"))

    narrative_key = _find_narrative_key(narratives, section_id)
    llm_suggestions = _parse_llm_suggestions(narratives.get(narrative_key, ""))

    events = warning_data.get("events", [])
    params = warning_data.get("params", {})
    window = int(params.get("window_minutes", 60))
    yellow_th = int(params.get("yellow_threshold", 2))
    orange_th = int(params.get("orange_threshold", 5))
    red_th = int(params.get("red_threshold", 10))

    level_names = pc.get("warning_level_names", {})
    fallback_suggestion = pc.get("warning_fallback_suggestion", "")

    lines = ["## %s" % title, ""]

    standard_tpl = pc.get("warning_standard_template", "")
    if standard_tpl:
        lines.append(
            standard_tpl.format(
                window=window, yellow_th=yellow_th, orange_th=orange_th, red_th=red_th, **level_names
            )
        )
    lines.append("")

    label_events = {}
    for event in events:
        label = event.get("secondary_label", "")
        level = event.get("level", "yellow")
        count = event.get("count", 0)
        time_str = event.get("trigger_time", "")[:16]
        if label not in label_events or count > label_events[label]["peak"]:
            label_events[label] = {"level": level, "peak": count, "time": time_str}

    sorted_alerts = sorted(label_events.items(), key=lambda x: x[1]["peak"], reverse=True)

    level_counts = {"red": 0, "orange": 0, "yellow": 0}
    for _, info in sorted_alerts:
        level_counts[info["level"]] += 1

    total_alerts = sum(level_counts.values())
    if total_alerts == 0:
        lines.append(pc.get("warning_no_trigger", ""))
    else:
        part_tpl = pc.get("warning_part_template", "{level_name} {count} 类")
        parts = []
        for lk in ("red", "orange", "yellow"):
            if level_counts[lk] > 0:
                parts.append(part_tpl.format(level_name=level_names.get(lk, lk), count=level_counts[lk]))
        if level_counts["red"] == 0:
            tpl = pc.get("warning_no_red_template", "")
            if tpl:
                lines.append(tpl.format(red_level=level_names.get("red", ""), parts="、".join(parts)))
        else:
            tpl = pc.get("warning_trigger_template", "")
            if tpl:
                lines.append(tpl.format(parts="、".join(parts)))

    lines.append("")

    critical = [x for x in sorted_alerts if x[1]["level"] in ("red", "orange")]
    if critical:
        label, info = critical[0]
        critical_tpl = pc.get("warning_critical_template", "")
        if critical_tpl:
            lines.append(
                critical_tpl.format(
                    label=label,
                    date=info["time"][:10],
                    window=window,
                    count=info["peak"],
                    level_name=level_names.get(info["level"], info["level"]),
                )
            )
    lines.append("")

    if sorted_alerts:
        header = pc.get("warning_table_header", "")
        if header:
            lines.append(header.format(window=window))
        lines.append(pc.get("warning_table_sep", "| --- | --- | ---: | --- | --- |"))
        row_tpl = pc.get("warning_table_row", "")
        for label, info in sorted_alerts:
            suggestion = llm_suggestions.get(label, "")
            if not suggestion:
                static = pc.get("warning_suggestions", {})
                suggestion = static.get(label, fallback_suggestion)
            if row_tpl:
                lines.append(
                    row_tpl.format(
                        level=level_names.get(info["level"], info["level"]),
                        label=label,
                        peak=info["peak"],
                        time=info["time"],
                        suggestion=suggestion,
                    )
                )

    lines.append("")
    lines.append("---")
    return "\n".join(lines)


def render_attribution_table(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    total = report_data.get("total", 0)
    tertiary_dist = report_data.get("l2_dist", {})

    title = _get_attr(section, "title", "")
    section_id = _get_attr(section, "id", "")
    narrative_key = _find_narrative_key(narratives, section_id)
    narrative = narratives.get(narrative_key, "")

    pc = profile_config or {}
    sorted_labels = sorted(tertiary_dist.items(), key=lambda x: x[1], reverse=True)
    num_categories = len(sorted_labels)

    lines = ["## %s（%d 类）" % (title, num_categories), ""]

    l1_map = _build_l1_map(report_data, section, pc)

    header = pc.get("attribution_table_header", "")
    sep = pc.get("attribution_table_sep", "")
    if header:
        lines.append(header)
    if sep:
        lines.append(sep)

    row_tpl = pc.get("attribution_table_row", "| {rank} | {l1} | {desc} | {count} | {pct}% | {root_cause} |")
    has_narrative = narrative and "|" in narrative

    for rank, (label, count) in enumerate(sorted_labels, 1):
        pct = round(count / total * 100, 1) if total > 0 else 0
        l1_tag = l1_map.get(label, "")
        if has_narrative:
            desc, root_cause = _extract_from_narrative(narrative, label)
        else:
            desc, root_cause = label, "—"
        lines.append(
            row_tpl.format(
                rank="%02d" % rank, l1=l1_tag, desc=desc or label, count=count, pct=pct, root_cause=root_cause
            )
        )

    total_tpl = pc.get("attribution_total_row", "| **合计** | — | — | **{total}** | **100.0%** | — |")
    lines.append(total_tpl.format(total=total))

    lines.append("")
    lines.append("---")
    return "\n".join(lines)


def render_samples_cards(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    evidence_data = _section_metric_result(report_data, section, profile_config or {}, "samples_metric_id", "buckets")
    fields = (profile_config or {}).get("sample_fields") or {}
    title = _get_attr(section, "title", "")
    section_id = _get_attr(section, "id", "")
    narrative_key = _find_narrative_key(narratives, section_id)
    narrative = narratives.get(narrative_key, "")

    pc = profile_config or {}
    buckets = evidence_data.get("buckets", []) if isinstance(evidence_data, dict) else []

    lines = ["## %s" % title, ""]

    if not buckets:
        lines.append(pc.get("samples_no_data", "暂无数据。"))
    else:
        max_items = int(pc.get("samples_max_items", 5))
        for bucket in buckets[:max_items]:
            label = bucket.get("key", "")
            samples = bucket.get("samples", [])
            if not samples:
                continue
            sample = samples[0] if isinstance(samples, list) else {}
            if not isinstance(sample, dict):
                continue

            excerpt = sample.get(fields.get("excerpt", "excerpt"), "")
            content = sample.get(fields.get("content", "content"), "")
            l1_tag = sample.get(fields.get("category", "category"), "")
            if not excerpt and content:
                excerpt = _extract_user_quote(content, pc.get("quote_speaker", "user"))

            summary = _get_summary_for_label(narrative, label)

            item_tpl = pc.get("samples_item_template", "### {label}")
            lines.append(item_tpl.format(label=label, l1=l1_tag))
            lines.append("")

            if summary:
                lines.append(summary)
            else:
                fallback_tpl = pc.get("samples_fallback_summary", "{label}")
                lines.append(fallback_tpl.format(label=label))
            lines.append("")

            if excerpt:
                quote_tpl = pc.get("samples_quote_template", '"{quote}"')
                lines.append(quote_tpl.format(quote=str(excerpt)[:200]))
            lines.append("")

            source_template = pc.get("samples_source_template")
            if source_template:
                values = {k: sample.get(v, "") for k, v in fields.items()}
                lines.extend([str(source_template).format_map({**sample, **values}), ""])

    lines.append("---")
    lines.append("")

    footer = pc.get("report_footer", [])
    if isinstance(footer, list):
        lines.extend(footer)

    return "\n".join(lines)


def render_daily_title(report_data: dict, narratives: dict, section: Any, profile_config: dict = None) -> str:
    pc = profile_config or {}
    title = pc.get("report_title", "")
    date_text = _format_config_template(pc.get("report_date_text", ""), report_data, pc)
    lines = []
    if title:
        lines.extend(["# %s" % title, ""])
    if date_text:
        lines.extend(["_%s_" % date_text, ""])
    return "\n".join(lines)


def render_daily_overall(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    pc = profile_config or {}
    top_data = _section_metric_result(report_data, section, pc, "daily_overall_metric_id", "daily_total") or _find_metric_result(report_data, "daily_top_problems")
    if not top_data:
        top_data = _find_metric_result(report_data, "daily_two_chapter_summary")
    province_dist = report_data.get("provinces", [])
    title = _get_attr(section, "title", "")

    total = top_data.get("daily_total") or report_data.get("total", 0)
    growth = top_data.get("daily_growth_pct")
    growth_text = _format_growth(growth)
    top_items = top_data.get("items", [])
    top_issue_text = "、".join(item.get("problem", "") for item in top_items[:3] if item.get("problem"))
    province_names = []
    for province in province_dist[:4]:
        if isinstance(province, dict):
            name = province.get("name", "")
        else:
            name = getattr(province, "name", "")
        if name:
            province_names.append(name)
    province_text = "、".join(province_names)

    conclusion_tpl = pc.get(
        "daily_overall_template",
        "当日记录合计 {total} 条，{growth_text}。主要类别为{top_issue_text}，主要区域为{province_text}。",
    )

    lines = ["## %s" % title, ""]
    lines.append(
        conclusion_tpl.format(
            total=total,
            growth_text=growth_text,
            top_issue_text=top_issue_text or "暂无明显集中事项",
            province_text=province_text or "暂无区域数据",
        )
    )
    chain_summary = top_data.get("chain_summary")
    if chain_summary:
        lines.extend(["", str(chain_summary)])
    narrative_key = _find_narrative_key(narratives, _get_attr(section, "id", ""))
    narrative = narratives.get(narrative_key, "")
    if narrative:
        lines.extend(["", narrative])
    lines.append("")
    return "\n".join(lines)


def render_daily_top_problems(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    pc = profile_config or {}
    data = _section_metric_result(report_data, section, pc, "daily_top_metric_id", "items") or _find_metric_result(report_data, "daily_top_problems")
    title = _get_attr(section, "title", "")
    items = data.get("items", [])
    max_items = int(pc.get("daily_top_max_items", 5))

    lines = ["## %s" % title, ""]
    if not items:
        lines.append(pc.get("daily_top_no_data", "暂无高频事项数据。"))
        lines.append("")
        return "\n".join(lines)

    rich = _as_bool(pc.get("daily_top_rich_table", False))
    if rich:
        lines.append(
            pc.get(
                "daily_top_rich_table_header",
                "| 排名 | 事项 | 事项简述 | 事项表现 | 原文 | 改进建议 |",
            )
        )
        lines.append(pc.get("daily_top_rich_table_sep", "| --- | --- | --- | --- | --- | --- |"))
        row_tpl = pc.get(
            "daily_top_rich_table_row",
            "| {rank} | {problem_meta} | {brief} | {sub_issues} | {quotes} | {optimization} |",
        )
    else:
        lines.append(
            pc.get(
                "daily_top_table_header",
                "| 排名 | 事项 | 事项简述 | 分类 | 累计数量 | 当日新增 | 当日占比 | 改进建议 |",
            )
        )
        lines.append(pc.get("daily_top_table_sep", "| --- | --- | --- | --- | ---: | ---: | ---: | --- |"))
        row_tpl = pc.get(
            "daily_top_table_row",
            "| {rank} | {problem} | {brief} | {category} | {cumulative} | {current} | {share}% | {optimization} |",
        )
    for item in items[:max_items]:
        values = _daily_top_row_values(item)
        lines.append(row_tpl.format(**values))
    chain_summary = data.get("chain_summary")
    if chain_summary:
        lines.extend(["", pc.get("daily_top_summary_label", "**小结**"), "", str(chain_summary)])
    lines.append("")
    return "\n".join(lines)


def render_daily_anomaly_actions(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    pc = profile_config or {}
    data = _section_metric_result(report_data, section, pc, "daily_warning_metric_id", "events") or _find_metric_result(report_data, "daily_anomaly_warning")
    events = data.get("events", [])
    params = data.get("params", {})
    title = _get_attr(section, "title", "")

    window = int(params.get("window_minutes", 30))
    threshold = int(params.get("window_threshold", 10))
    growth = params.get("growth_threshold_pct", 30)

    lines = ["## %s" % title, "", "### 1. 异常数据预警", ""]
    rule_tpl = pc.get(
        "daily_warning_rule_template",
        "预警规则：{window}分钟内同类事项量达到{threshold}件或当日环比上涨{growth}%及以上。",
    )
    lines.append(rule_tpl.format(window=window, threshold=threshold, growth=growth))
    lines.append("")

    if not events:
        lines.append(pc.get("daily_warning_no_data", "当日未触发异动预警。"))
    else:
        summary_tpl = pc.get("daily_warning_summary_template")
        if summary_tpl:
            lines.append(summary_tpl.format(count=len(events)))
            lines.append("")
        markers = pc.get("daily_warning_event_markers", [])
        for idx, event in enumerate(events, 1):
            marker = markers[idx - 1] if idx - 1 < len(markers) else "%d." % idx
            if event.get("problem_manifestation") or event.get("trigger_text"):
                lines.append(
                    "%s、事项表现：%s"
                    % (
                        marker,
                        event.get("problem_manifestation") or event.get("title") or event.get("label", ""),
                    )
                )
                reason = event.get("trigger_text") or _warning_reason(event, window, pc)
                if reason:
                    lines.append("触发情况：%s" % reason)
                quotes = event.get("samples") or []
                for quote in quotes[:3]:
                    lines.append('样本原文："%s"' % _escape_text(str(quote)))
                lines.append("")
            else:
                lines.append(
                    pc.get(
                        "daily_warning_event_template",
                        "{marker}{label}：{reason}。",
                    ).format(
                        idx=idx,
                        marker=marker,
                        label=event.get("label", ""),
                        reason=_warning_reason(event, window, pc) or "达到预警条件",
                    )
                )

    lines.extend(["", "### 2. 整改落地措施", ""])
    if not events:
        lines.append(pc.get("daily_action_no_data", "暂无触发预警的记录。"))
    else:
        labels = "、".join(event.get("label", "") for event in events if event.get("label"))
        action_lines = pc.get("daily_action_lines", [])
        if action_lines:
            for line_tpl in action_lines:
                lines.append(line_tpl.format(labels=labels))
        else:
            action_tpl = pc.get(
                "daily_action_template",
                '针对"{labels}"复核异常记录及其来源。',
            )
            lines.append(action_tpl.format(labels=labels))

    narrative_key = _find_narrative_key(narratives, _get_attr(section, "id", ""))
    narrative = narratives.get(narrative_key, "")
    if narrative:
        lines.extend(["", narrative])
    lines.append("")
    return "\n".join(lines)


def render_two_chapter_overall(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    data = _find_metric_result(report_data, _section_metric_id(section, profile_config))
    title = _get_attr(section, "title", "")
    text = data.get("overall_text") or (profile_config or {}).get("two_chapter_overall_no_data", "暂无数据。")
    return "## %s\n\n%s\n" % (title, text)


def render_two_chapter_top_items(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    pc = profile_config or {}
    data = _find_metric_result(report_data, _section_metric_id(section, profile_config))
    target_data = (
        _section_metric_result(report_data, section, pc, "two_chapter_target_metric_id", "target_rows")
        or data
    )
    focus_data = (
        _section_metric_result(report_data, section, pc, "two_chapter_focus_metric_id", "focus_rows") or data
    )
    title = _get_attr(section, "title", "")
    target_rows = target_data.get("target_rows") or target_data.get("rows") or []
    focus_rows = focus_data.get("focus_rows") or focus_data.get("rows") or []
    is_first_report = bool((target_data or data).get("is_first_report", False))

    if is_first_report:
        header = pc.get(
            "two_chapter_table_header_first", "| 序号 | 问题 | 主要问题 | 新增数量 | 占比 | 样本原文 |"
        )
        sep = pc.get("two_chapter_table_sep_first", "| --- | --- | --- | ---: | ---: | --- |")
    else:
        header = pc.get(
            "two_chapter_table_header",
            "| 序号 | 问题 | 主要问题 | 累计数量 | 新增数量 | 占比 | 环比 | 样本原文 |",
        )
        sep = pc.get("two_chapter_table_sep", "| --- | --- | --- | ---: | ---: | ---: | --- | --- |")

    lines = ["## %s" % title, ""]
    lines.extend([pc.get("two_chapter_focus_heading", "主要类别"), "", header, sep])
    if focus_rows:
        lines.extend(_two_chapter_table_rows(focus_rows, is_first_report))
    else:
        if is_first_report:
            lines.append(pc.get("two_chapter_no_focus_first", "| / | / | / | / | / | / |"))
        else:
            lines.append(pc.get("two_chapter_no_focus", "| / | / | / | / | / | / | / | / |"))

    lines.extend(["", pc.get("two_chapter_target_heading", "关注类别"), "", header, sep])
    if target_rows:
        lines.extend(_two_chapter_table_rows(target_rows, is_first_report))
    else:
        if is_first_report:
            lines.append(pc.get("two_chapter_no_target_first", "| / | / | / | / | / | / |"))
        else:
            lines.append(pc.get("two_chapter_no_target", "| / | / | / | / | / | / | / | / |"))
    lines.append("")
    return "\n".join(lines)


def render_summary_overall(
    report_data: dict, narratives: dict, section: Any, profile_config: dict = None
) -> str:
    pc = profile_config or {}
    data = _find_metric_result(report_data, _section_metric_id(section, pc))
    title = _get_attr(section, "title", "")
    report_title = pc.get("summary_title", "")
    subtitle = pc.get("summary_subtitle", "")
    _stats = data.get("stats", {}) if data else {}
    if _stats.get("start_date_text") and _stats.get("end_date_text"):
        subtitle = "(%s-%s)" % (_stats["start_date_text"], _stats["end_date_text"])
    no_data = pc.get("summary_no_data", "暂无数据。")

    if not data:
        return "## %s\n\n%s\n" % (title, no_data)

    overall_text = data.get("overall_text", "")
    data_source_text = data.get("data_source_text", "")
    hotspot_text = data.get("hotspot_text", "")
    region_text = data.get("region_text", "")

    if not overall_text:
        return "## %s\n\n%s\n" % (title, no_data)

    lines = []
    if report_title:
        lines.extend(["# %s" % report_title, ""])
    if subtitle:
        lines.extend(["_%s_" % subtitle, ""])
    lines.extend(["## %s" % title, "", overall_text, ""])
    headings = pc.get("summary_headings") or {}
    for key, default, body in (
        ("source", "数据来源", data_source_text),
        ("topic", "主要主题", hotspot_text),
        ("region", "区域分布", region_text),
    ):
        if body:
            lines.extend([f"**{headings.get(key, default)}**，{body}", ""])
    return "\n".join(lines)


def render_placeholder(report_data: dict, narratives: dict, section: Any, profile_config: dict = None) -> str:
    title = _get_attr(section, "title", "")
    renderer = _get_attr(section, "renderer", "")
    logger.warning(
        "Using placeholder renderer for section: %s (renderer: %s)" % (_get_attr(section, "id", ""), renderer)
    )
    return "## %s\n\n> 此章节使用占位渲染器（%s）。\n" % (title, renderer)


def _build_l1_map(report_data: dict, section: Any, pc: dict) -> dict:
    evidence = _section_metric_result(report_data, section, pc, "samples_metric_id", "buckets")
    name = (pc.get("sample_fields") or {}).get("category", "category")
    mapping = {}
    for bucket in evidence.get("buckets", []):
        samples = bucket.get("samples") or []
        if samples and isinstance(samples[0], dict) and samples[0].get(name):
            mapping[bucket.get("key", "")] = samples[0][name]
    return mapping


def _extract_from_narrative(narrative: str, label: str) -> tuple:
    for line in narrative.split("\n"):
        if label in line and "|" in line:
            parts = [p.strip() for p in line.split("|") if p.strip()]
            if len(parts) >= 3:
                return parts[2], parts[3] if len(parts) > 3 else ""
    return "", ""


def _get_summary_for_label(narrative: str, label: str) -> str:
    if not narrative:
        return ""
    lines = narrative.split("\n")
    for i, line in enumerate(lines):
        if label in line:
            idx = line.find("总结：")
            if idx >= 0:
                return line[idx + 3 :].strip()
            for j in range(i + 1, min(i + 4, len(lines))):
                next_line = lines[j].strip()
                if next_line.startswith("总结："):
                    return next_line[3:].strip()
                if next_line.startswith("###") or next_line.startswith("##"):
                    break
    return ""


def _extract_user_quote(content: str, speaker: str = "user") -> str:
    if not content:
        return ""
    try:
        messages = content if isinstance(content, list) else json.loads(content)
        if isinstance(messages, list):
            for msg in messages:
                if isinstance(msg, dict) and speaker in msg:
                    return str(msg[speaker])
    except (json.JSONDecodeError, TypeError):
        return str(content)
    return ""


def _parse_llm_suggestions(narrative_text: str) -> dict[str, str]:
    if not narrative_text:
        return {}
    json_match = re.search(r"\{[^{}]*\}", narrative_text, re.DOTALL)
    if json_match:
        try:
            result = json.loads(json_match.group())
            if isinstance(result, dict):
                return {str(k): str(v) for k, v in result.items() if k and v}
        except (json.JSONDecodeError, ValueError):
            pass
    suggestions = {}
    for line in narrative_text.splitlines():
        line = line.strip()
        if "|" in line:
            parts = [p.strip() for p in line.split("|", 1)]
            if len(parts) == 2 and parts[0] and parts[1]:
                suggestions[parts[0]] = parts[1]
    return suggestions


def _find_metric_result(report_data: dict, metric_id: str) -> dict[str, Any]:
    result = (report_data.get("metric_results") or {}).get(metric_id)
    if isinstance(result, dict):
        return result
    raw = report_data.get("raw", {})
    if isinstance(raw, dict):
        for chapter_data in raw.values():
            if isinstance(chapter_data, dict) and isinstance(chapter_data.get(metric_id), dict):
                return chapter_data[metric_id]
    value = report_data.get(metric_id)
    return value if isinstance(value, dict) else {}


def _section_metric_id(section: Any, profile_config: dict | None = None) -> str:
    pc = profile_config or {}
    configured = (
        pc.get("two_chapter_metric_id")
        or pc.get("two_chapter_overall_metric_id")
        or pc.get("report_date_metric_id")
    )
    if configured:
        return str(configured)
    metrics = _get_attr(section, "metrics", ())
    if metrics:
        return str(metrics[0])
    return "daily_two_chapter_summary"


def _section_metric_result(
    report_data: dict, section: Any, pc: dict[str, Any], config_key: str, output_key: str
) -> dict[str, Any]:
    configured = pc.get(config_key)
    if configured:
        result = _find_metric_result(report_data, str(configured))
        if result:
            return result
    for metric_id in _get_attr(section, "metrics", ()) or ():
        result = _find_metric_result(report_data, str(metric_id))
        if not result:
            continue
        if result.get("output_key") == output_key or output_key in result:
            return result
    return {}


def _format_config_template(template: Any, report_data: dict, profile_config: dict | None = None) -> str:
    text = str(template or "")
    if not text:
        return ""
    top_data = _find_metric_result(report_data, "daily_top_problems")
    if not top_data.get("report_date_cn"):
        top_data = _find_metric_result(report_data, "daily_two_chapter_summary")
    if not top_data.get("report_date_cn"):
        top_data = _find_metric_result(
            report_data, str((profile_config or {}).get("two_chapter_metric_id", ""))
        )
    if not top_data.get("report_date_cn"):
        top_data = _find_metric_result(
            report_data, str((profile_config or {}).get("report_date_metric_id", ""))
        )
    if not top_data.get("report_date_cn"):
        top_data = _find_metric_result(
            report_data, str((profile_config or {}).get("two_chapter_overall_metric_id", ""))
        )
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


def _escape_table(value: Any) -> str:
    return str("" if value is None else value).replace("|", "\\|").replace("\n", " ").strip()


def _two_chapter_table_rows(rows: list[dict[str, Any]], is_first_report: bool = False) -> list[str]:
    result = []
    for idx, row in enumerate(rows, 1):
        quotes = row.get("quotes") or []
        quote_text = "<br>".join("“%s”" % _escape_table(q) for q in quotes) if quotes else "/"
        if is_first_report:
            result.append(
                "| {idx} | {category} | {description} | {current} | {share} | {quotes} |".format(
                    idx=idx,
                    category=_escape_table(row.get("category", "")),
                    description=_escape_table(row.get("description", "")),
                    current=row.get("current_count", 0),
                    share="%.1f%%" % row.get("share_of_type_pct", 0.0),
                    quotes=quote_text,
                )
            )
        else:
            result.append(
                "| {idx} | {category} | {description} | {cumulative} | {current} | {share} | {growth} | {quotes} |".format(
                    idx=idx,
                    category=_escape_table(row.get("category", "")),
                    description=_escape_table(row.get("description", "")),
                    cumulative=row.get("cumulative_count", 0),
                    current=row.get("current_count", 0),
                    share="%.1f%%" % row.get("share_of_type_pct", 0.0),
                    growth=_escape_table(row.get("growth_text", "")),
                    quotes=quote_text,
                )
            )
    return result


def _daily_top_row_values(item: dict[str, Any]) -> dict[str, Any]:
    sub_issues = item.get("sub_issues") or []
    return {
        "rank": item.get("rank", ""),
        "problem": _escape_table(item.get("problem", "")),
        "problem_meta": _escape_table(
            "%s（累计%s，当日新增%s，占比%s%%）"
            % (
                item.get("problem", ""),
                item.get("cumulative_count", 0),
                item.get("current_count", 0),
                item.get("share_pct", 0),
            )
        ),
        "brief": _escape_table(item.get("brief", "")),
        "category": _escape_table(item.get("category", "")),
        "cumulative": item.get("cumulative_count", 0),
        "current": item.get("current_count", 0),
        "share": item.get("share_pct", 0),
        "optimization": _escape_table(item.get("optimization", "")),
        "sub_issues": _escape_table(_format_sub_issues_md(sub_issues)),
        "quotes": _escape_table(_format_quotes_md(sub_issues, item.get("samples") or [])),
    }


def _format_sub_issues_md(sub_issues: list[dict[str, Any]]) -> str:
    if not sub_issues:
        return "—"
    parts = []
    for issue in sub_issues:
        count = issue.get("count") or 0
        share = issue.get("share_pct") or 0
        suffix = "（%s件，%s%%）" % (count, share) if count else ""
        desc = str(issue.get("description") or "").strip()
        parts.append("• %s%s：%s" % (issue.get("title", ""), suffix, desc))
    return "<br>".join(parts)


def _format_quotes_md(sub_issues: list[dict[str, Any]], samples: list[dict[str, Any]]) -> str:
    quotes = []
    for issue in sub_issues:
        quotes.extend(issue.get("quotes") or [])
    if not quotes:
        for sample in samples[:2]:
            text = sample.get("excerpt") or sample.get("summary") or sample.get("content") or ""
            if text:
                quotes.append(str(text))
    if not quotes:
        return "—"
    return "<br>".join("'%s'" % str(quote).strip()[:160] for quote in _unique_text(quotes)[:4])


def _warning_reason(event: dict[str, Any], window: int, pc: dict[str, Any]) -> str:
    reasons = []
    if event.get("window_peak"):
        reasons.append(
            pc.get(
                "daily_warning_window_reason",
                "{window}分钟峰值 {peak} 件",
            ).format(window=window, peak=event.get("window_peak"))
        )
    if event.get("growth_pct") is not None:
        reasons.append(
            pc.get(
                "daily_warning_growth_reason",
                "当日环比上涨 {growth}%",
            ).format(growth=event.get("growth_pct"))
        )
    return "，".join(reasons)


def _escape_text(value: str) -> str:
    return value.replace("\n", " ").strip()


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


def _find_metric_data(raw: dict, metric_id: str) -> dict:
    for _ch_id, ch_metrics in raw.items():
        if isinstance(ch_metrics, dict) and metric_id in ch_metrics:
            return ch_metrics[metric_id] or {}
    return {}


def _get_chapter_summary(chapter_id: str, report_data: dict, pc: dict) -> str:
    templates = (pc or {}).get("chapter_summary_templates") or {}
    template = templates.get(chapter_id) or ""
    if not template:
        return ""

    def resolve(match):
        metric, *keys = match.group(1).split(".")
        value = _find_metric_result(report_data, metric)
        for key in keys:
            if not isinstance(value, dict):
                return ""
            value = value.get(key)
        return str(value) if isinstance(value, (str, int, float)) else ""

    return re.sub(r"\{([\w.]+)\}", resolve, str(template))


def _collect_months(node, found: set[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in {"month", "month_key"} and isinstance(value, str):
                text = value.strip()[:7]
                if len(text) == 7 and text[4] == "-" and text[:4].isdigit():
                    found.add(text)
            else:
                _collect_months(value, found)
    elif isinstance(node, list):
        for item in node:
            _collect_months(item, found)


def report_period_label(data_dict: dict) -> str:
    found: set[str] = set()
    _collect_months(data_dict, found)
    months = sorted(found)
    if not months:
        return ""
    first, last = months[0], months[-1]
    first_year, first_month = first[:4], int(first[5:7])
    last_year, last_month = last[:4], int(last[5:7])
    if first == last:
        return "%s年%d月" % (first_year, first_month)
    if first_year == last_year:
        return "%s年%d-%d月" % (first_year, first_month, last_month)
    return "%s年%d月-%s年%d月" % (first_year, first_month, last_year, last_month)
