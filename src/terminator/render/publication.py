from __future__ import annotations

import math
import re
from html import escape

from terminator.render.renderers_core import _find_metric_data


def chart_points(spec: str, raw: dict) -> list[tuple[str, float]]:
    fields = [field.strip() for field in spec.split("|")]
    if len(fields) < 5 or fields[4] not in {"line", "bar", "barh", "pie", "area"}:
        return []
    if any(opt and not opt.startswith(("strict_rows=", "color=", "captioned=")) for opt in fields[7:]):
        return []
    data = _find_metric_data(raw, fields[0])
    rows = data.get(fields[1]) if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    limit = int(fields[6]) if len(fields) > 6 and re.fullmatch(r"\d{1,8}", fields[6]) else 0
    totals: dict[str, float] = {}
    for row in rows[:limit or None]:
        if not isinstance(row, dict):
            return []
        label, value = row.get(fields[2]), row.get(fields[3])
        if type(label) not in (str, float, int) or not str(label).strip():
            return []
        if type(value) not in (int, float) or abs(value) > 1e100 or not math.isfinite(value):
            return []
        key = str(label)
        totals[key] = totals.get(key, 0) + value
        if len(totals) > 80:
            return []
    return list(totals.items())


def compact_area(points: list[tuple[str, float]], ceiling: float) -> str:
    coords, labels = [], []
    monthly = all(re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", key) for key, _ in points)
    same_year = monthly and len({key[:4] for key, _ in points}) == 1
    for i, (key, value) in enumerate(points):
        x = 100 * i / (len(points) - 1)
        y = 100 - 100 * value / ceiling
        coords.append(f"{x:.5f},{y:.5f}")
        short = f"{int(key[-2:])}月" if same_year else key
        tip = escape(f"{key} · {value:,}")
        labels.append(f'<span tabindex="0" style="left:{x:.5f}%;--val:{y:.5f}%" title="{tip}" aria-label="{tip}">'
                      f'<b>{int(value) if float(value).is_integer() else value:,}</b><small>{escape(short)}</small></span>')
    path = " ".join(coords)
    year = f'<small>{points[0][0][:4]} 年</small>' if same_year else ""
    return (f'<div class="report-area">{year}<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">'
            f'<polygon points="0,100 {path} 100,100" fill="currentColor" opacity=".14"/>'
            f'<polyline points="{path}" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke" fill="none"/>'
            f'</svg>{"".join(labels)}</div>')


def compact_bars(points: list[tuple[str, float]], ceiling: float) -> str:
    bars = []
    for key, value in points:
        label = escape(key)
        number = f"{value:,}" if not float(value).is_integer() else f"{int(value):,}"
        bars.append(
            f'<div class="bar-slot" tabindex="0" title="{label} · {number}">'
            f'<span style="height:{value/ceiling*100:.6f}%"><b>{number}</b></span>'
            f'<small>{label}</small></div>'
        )
    return '<div class="report-bars">' + ''.join(bars) + '</div>'


def responsive_ring(spec: str, raw: dict, primary: str) -> str:
    import json
    from urllib.parse import unquote
    from terminator.render.chart_docx import _GROUP_COLORS, _series_palette
    from terminator.render.kpi_card import format_value
    from terminator.render.share_charts import chart_data, donut_shares

    fields = spec.split("|")
    if len(fields) < 8 or fields[4] != "share_chart":
        return ""
    try:
        cfg = json.loads(unquote(next(f[12:] for f in fields[7:] if f.startswith("share_chart="))))
    except (StopIteration, ValueError):
        return ""
    if not isinstance(cfg, dict) or cfg.get("chart_type") != "donut":
        return ""
    data = _find_metric_data(raw, fields[0])
    rows, opts, limit = chart_data(data, cfg)
    value = cfg.get("value", "count")
    if isinstance(value, list):
        if len(value) != 1:
            return ""
        value = value[0]
    shares = value == "share_pct" or opts.get("donut_basis") == "percent"
    result = donut_shares(data, rows, cfg.get("label", "key"), value, limit, shares,
                          opts.get("donut_complete") is True, opts.get("donut_total") or "")
    if result["problem"] or len(result["items"]) > 8:
        return ""
    colors = _series_palette(cfg.get("color") or opts.get("color") or primary or "#3b32f9", _GROUP_COLORS)
    legend, arcs = [], []
    start = 0.0
    for i, (key, n, pct, other) in enumerate(result["items"]):
        color = "#868a97" if other else colors[i % len(colors)]
        arcs.append(f"{color} {start:.5f}% {start+pct:.5f}%")
        start += pct
        label = escape(str(key))
        legend.append(f'<span style="--key:{color}" title="{label} · {format_value(n)}">{label} {format_value(pct)}%</span>')
    center = result["center"]
    unit = escape(str(opts.get("unit") or cfg.get("unit") or ""))
    caption = "全量未知" if center is None else f"总量<b>{format_value(center)}{unit}</b>"
    return (f'<div class="report-ring"><div style="background:conic-gradient({",".join(arcs)})">'
            f'<span>{caption}</span></div><div>{"".join(legend)}</div></div>')


def vector_plot(kind: str, points: list[tuple[str, float]]) -> str:
    if not 1 < len(points) <= 32 or any(v < 0 for _, v in points):
        return ""
    small = len(points) <= 6 and all(len(f"{v:,}".removesuffix(".0")) <= (5 if len(points) <= 4 else 3) for _, v in points)
    if kind == "area" and small:
        if all(len(k) <= 3 for k, _ in points) or all(re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", k) and k[:4] == points[0][0][:4] for k, _ in points):
            return compact_area(points, max(v for _, v in points) or 1)
    if kind not in ("line", "bar"):
        return ""
    ceiling = max(v for _, v in points) or 1
    if kind == "bar" and small and all(len(k) <= 6 for k, _ in points):
        return compact_bars(points, ceiling)
    width = max(690, 86 * len(points))
    step = (width - 82) / len(points)
    ticks, marks, line = [], [], []
    for tick in range(5):
        y = 246 - tick * 53
        ticks.append(
            f'<path d="M66 {y}H{width - 12}" stroke="var(--line)" />'
            f'<text x="57" y="{y+5}" text-anchor="end">{ceiling * tick / 4:,.2f}</text>'
        )
    for i, (key, value) in enumerate(points):
        x = 66 + step * (i + 0.5)
        y = 246 - 212 * value / ceiling
        line.append(f"{x:.2f},{y:.2f}")
        tip = escape(f"{key} · {value:,}")
        mark = (f'<circle cx="{x}" cy="{y}" r="5"/>' if kind == "line" else
                f'<rect x="{x-21}" y="{y}" width="42" height="{246-y}" rx="2"/>')
        short = key if len(key) <= 10 else key[:8] + "…"
        marks.append(
            f'<g tabindex="0" aria-label="{tip}"><title>{tip}</title>{mark}'
            f'<text x="{x}" y="{y-12}" font-weight="600">{value:,}</text>'
            f'<text x="{x}" y="270">{escape(short)}</text>'
            f'<rect x="{x-step/2}" y="0" width="{step}" height="280" fill="transparent"/></g>'
        )
    curve = f'<polyline fill="none" stroke="currentColor" stroke-width="3" points="{" ".join(line)}"/>' if kind == "line" else ""
    return (
        f'<div class="vector"><svg viewBox="0 0 {width} 286" style="min-width:{int(width*.8)}px" '
        f'text-anchor="middle" fill="currentColor">{"".join(ticks)}{curve}{"".join(marks)}</svg></div>'
    )


def data_strip(spec: str, raw: dict) -> str:
    points = chart_points(spec, raw)
    if not points:
        return ""
    labels = "".join(
        f'<li tabindex="0"><span>{escape(key)}</span><b>{value:,}</b></li>'
        for key, value in points
    )
    plot = vector_plot(spec.split('|')[4], points)
    return f'{plot}<figcaption><details><summary>查看图中数据</summary><ul>{labels}</ul></details></figcaption>'


def _literal(key: str) -> str:
    text = " ".join(key.splitlines())
    return escape(text).replace("|", "&#124;").replace("[", "&#91;").replace("]", "&#93;").replace("`", "&#96;")


def markdown_charts(text: str, raw: dict, compact: bool = False) -> str:
    def replace(match: re.Match) -> str:
        spec = match[1]
        fields = spec.split("|")
        title = fields[5].strip() if len(fields) > 5 else ""
        if len(fields) >= 9 and fields[4].strip() == "heat":
            from terminator.render.chart_docx import _matrix_from_rows

            keys = [part.strip() for part in fields]
            data = _find_metric_data(raw, keys[0])
            rows = data.get(keys[1]) if isinstance(data, dict) else None
            if isinstance(rows, list) and 0 < len(rows) <= 80 and all(
                isinstance(row, dict) and all(isinstance(row.get(k), (str, int)) and row[k] for k in keys[7:9])
                and type(row.get(keys[3])) in (int, float) and abs(row[keys[3]]) <= 1e100 for row in rows
            ):
                labels, columns, values = _matrix_from_rows(
                    rows, keys[7], keys[8], any(v.lower() in ("transpose=true", "transpose=1", "transpose=yes") for v in keys[9:]), keys[3]
                )
                if labels and 0 < len(columns) <= 12 and len({(str(row[keys[7]]), str(row[keys[8]])) for row in rows}) == len(labels) * len(columns):
                    lines = ["| 分组 | " + " | ".join(map(_literal, columns)) + " |", "| --- |" + " ---: |" * len(columns)]
                    for label, cells in zip(labels, values):
                        lines.append("| " + _literal(label) + " | " + " | ".join(f"{value:g}" for value in cells) + " |")
                    return "\n".join(lines)
        points = chart_points(spec, raw)
        if not points:
            return "> " + (title or "图表") + " · 图形详见配套网页或 Word 报告。"
        peak = max(abs(value) for _, value in points) or 1
        if compact:
            return " · ".join(f"{_literal(key)} **{value:,}**" for key, value in points)
        lines = ["| 项目 | 数值 | 相对规模（绝对值） |", "| :--- | ---: | :--- |"]
        for key, value in points:
            label = _literal(key)
            bar = "▰" * round(abs(value) / peak * 12)
            lines.append(f"| {label} | {value:,} | {bar} |")
        return "\n".join(lines)

    return re.sub(r"(?m)^\[图表\][ \t]+(.+)$", replace, text)


def markdown_layout(text: str, raw: dict, layout: str, period: str) -> str:
    rendered = markdown_charts(text, raw, layout == "brief")
    if layout not in ("brief", "archive"):
        return rendered
    parts = rendered.strip().split("\n\n")
    if not parts or not parts[0].startswith("# "):
        return rendered
    lead, *body = parts
    if layout == "brief":
        after_heading = True
        lines = [lead]
        for block in body:
            if after_heading and block and not block.startswith(("#", ">", "|", "-", "*", "!", "[", "<", "`")):
                block = "> " + block.replace("\n", "\n> ")
            after_heading = block.startswith(("## ", "### "))
            lines.append(block)
        return "\n\n".join(lines)
    headings = [b.splitlines()[0][3:] for b in body if b.startswith("## ")]
    lines = [lead]
    if period:
        lines.append("> 数据覆盖 " + period)
    if headings:
        lines.append("**章节索引**\n\n" + "\n".join(f"- {title}" for title in headings))
    for block in body:
        if block.startswith("## "):
            lines.append("---")
        lines.append(block)
    return "\n\n".join(lines)
