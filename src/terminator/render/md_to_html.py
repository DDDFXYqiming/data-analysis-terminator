from __future__ import annotations

import html
import json
import re
from typing import Any

from terminator.render.blocks import markdown_to_blocks
from terminator.render.export_layout import ratios_for, readable_px, table_floors_px
from terminator.render.table_cell_marks import TONES
from terminator.render.table_merge import parse_merges
from terminator.render.table_rows import split_table_row


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _spark_svg(raw: Any) -> str:
    if not isinstance(raw, list) or not 1 <= len(raw) <= 12:
        return ""
    segments: list[list] = []
    run: list = []
    for point in [*raw, None]:
        if point is None:
            if run:
                segments.append(run)
                run = []
        elif (isinstance(point, list) and len(point) == 2 and all(type(n) in (int, float) for n in point)
              and 0 <= point[0] <= 100 and 0 <= point[1] <= 24):
            run.append(point)
        else:
            return ""
    if not segments:
        return ""
    parts = []
    for segment in segments:
        if len(segment) == 1:
            x, y = segment[0]
            parts.append(f'<circle cx="{x}" cy="{y}" r="2" />')
        else:
            points = " ".join(f"{x},{y}" for x, y in segment)
            parts.append(f'<polyline points="{points}" />')
    return '<svg viewBox="0 0 100 24" aria-hidden="true">' + "".join(parts) + "</svg>"


def _styled_td(text: str, bar: Any, mark: Any, spark: Any, href: Any = None, alert: Any = None) -> str:
    from .number_display import display_link

    content = _e(text)
    link = display_link(href, {"kind": "link"})
    if link:
        content = f'<a href="{_e(link)}" rel="noreferrer">{content}</a>'
    if alert is True:
        content = f'<span style="color:#a61d24" title="超出显示阈值">{content}</span>'
    trend = _spark_svg(spark)
    if trend:
        return f'<td><span class="table-spark">{trend}<span>{content}</span></span></td>'
    if (isinstance(mark, list) and len(mark) == 2 and isinstance(mark[0], str) and
            isinstance(mark[1], str) and mark[1] in TONES):
        content += f'<span class="data-mark is-{mark[1]}">{_e(mark[0])}</span>'
    if not isinstance(bar, list) or len(bar) != 4 or not isinstance(bar[3], bool):
        return f"<td>{content}</td>"
    zero, left, width, negative = bar
    if any(type(n) not in (float, int) or not 0 <= n <= 100 for n in (zero, left, width)):
        return f"<td>{content}</td>"
    if left + width > 100.000001:
        return f"<td>{content}</td>"
    fill = ""
    if width:
        negative_class = " is-negative" if negative else ""
        fill = f'<span aria-hidden="true" class="data-bar-fill{negative_class}" style="left:{left}%;width:{width}%"></span>'
    return (
        '<td class="data-bar-cell"><div class="data-bar-track">'
        f'<span aria-hidden="true" class="data-bar-zero" style="left:{zero}%"></span>{fill}'
        f'<span class="data-bar-value">{content}</span></div></td>'
    )


def _md_table_to_html(lines: list[str], styles: dict | None = None, *, in_row: bool = False) -> str:
    if len(lines) < 2:
        return ""
    headers = split_table_row(lines[0])
    rows = []
    for line in lines[2:]:
        cells = split_table_row(line)
        if len(cells) == len(headers):
            rows.append(cells)

    if not headers:
        return ""
    if in_row:
        raw_widths = (styles or {}).get("widths")
        locks = raw_widths if isinstance(raw_widths, list) else ()
        weights = table_floors_px(headers, rows, locks)
        root = '<div class="row-table-scroll" role="region" tabindex="0" aria-label="报告表格">'
        html_out = [root, f'<table class="data-table" style="table-layout:fixed;min-width:{sum(weights)}px">']
    else:
        col_lens = [max(len(h), 2) for h in headers]
        total = sum(col_lens)
        weights = [max(0.08 * total, length) for length in col_lens]
        html_out = ['<table class="data-table" style="table-layout:fixed">']
    weight_sum = sum(weights)
    col_pcts = [round(100 * weight / weight_sum, 4) for weight in weights]
    html_out.append("<colgroup>")
    html_out.append("".join(f'<col style="width:{p}%">' for p in col_pcts))
    html_out.append("</colgroup>")
    from .blocks import header_groups, header_runs

    groups = header_groups(styles, len(headers))
    html_out.append("<thead><tr>")
    if groups:
        for i, end, group in header_runs(groups):
            if group:
                html_out.append(f'<th scope="colgroup" colspan="{end-i}">{_e(group)}</th>')
            else:
                html_out.append(f'<th scope="col" rowspan="2">{_e(headers[i])}</th>')
        html_out.append("</tr><tr>")
        html_out.extend(f'<th scope="col">{_e(h)}</th>' for h, g in zip(headers, groups) if g)
    else:
        html_out.append("".join(f"<th>{_e(h)}</th>" for h in headers))
    html_out.append("</tr></thead><tbody>")
    def style_at(name: str, r: int, c: int):
        group = (styles or {}).get(name)
        if isinstance(group, list) and r < len(group) and isinstance(group[r], list) and c < len(group[r]):
            return group[r][c]
        return None

    merge_runs = (styles or {}).get("merges")
    starts: dict[tuple[int, int], int] = {}
    covered: set[tuple[int, int]] = set()
    for col_index, runs in enumerate(parse_merges(merge_runs, len(rows), len(headers))):
        for start, span in runs:
            starts[start, col_index] = span
            covered.update((row, col_index) for row in range(start + 1, start + span))
    for row_index, row in enumerate(rows):
        cells_html = []
        for i, c in enumerate(row):
            if (row_index, i) in covered:
                continue
            cell_html = _styled_td(c, style_at("bars", row_index, i), style_at("marks", row_index, i),
                                   style_at("sparks", row_index, i), style_at("display_links", row_index, i),
                                   style_at("display_alerts", row_index, i))
            span = starts.get((row_index, i))
            if span:
                cell_html = cell_html.replace("<td", f'<td rowspan="{span}"', 1)
            cells_html.append(cell_html)
        html_out.append("<tr>" + "".join(cells_html) + "</tr>")
    html_out.append("</tbody></table>")
    if in_row:
        html_out.append("</div>")
    return "".join(html_out)


def _read_row(lines: list[str], start: int) -> tuple[list[str], int] | None:
    columns: list[list[str]] = []
    for i in range(start+1, len(lines)):
        marker = lines[i].strip()
        if marker == "[并排列]":
            columns.append([])
        elif marker == "[并排结束]":
            return (["\n".join(column) for column in columns], i+1) if columns else None
        elif marker.startswith("[并排开始]") or (marker and not columns):
            return None
        elif columns:
            columns[-1].append(lines[i])
    return None


def _md_to_html(md: str, *, in_row: bool = False) -> str:
    lines = md.split("\n")
    out = []
    styles = None
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if not in_row and stripped.startswith("[并排开始]"):
            row = _read_row(lines, i)
            if row is not None:
                columns, i = row
                parts = stripped.removeprefix("[并排开始]").strip().split("|")
                cells = []
                for md_column, grow in zip(columns, ratios_for(parts, len(columns))):
                    if not md_column.strip():
                        continue
                    minimum = round(readable_px(markdown_to_blocks(md_column), for_html=True))
                    cell = _md_to_html(md_column, in_row=True)
                    style = " is-kpi" if "<p>本期（" in cell and "<p>对比（" in cell else ""
                    cells.append(
                        f'<div class="block-row-cell{style}" style="--block-min:{minimum}px;--block-grow:{grow:g}">{cell}</div>'
                    )
                if cells:
                    out.append('<div class="block-row">' + "".join(cells) + '</div>')
                continue
        if stripped.startswith("[表格展示] ") and i + 2 < len(lines) and all(
            line.strip().startswith("|") for line in lines[i + 1:i + 3]
        ):
            try:
                raw = json.loads(stripped[len("[表格展示] "):])
                styles = raw if isinstance(raw, dict) else None
            except (ValueError, RecursionError):
                styles = None
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and lines[i + 1].strip().startswith("|"):
            table_lines = []
            while i < len(lines):
                cur_s = lines[i].strip()
                if cur_s.startswith("|"):
                    table_lines.append(cur_s)
                    i += 1
                elif not cur_s or cur_s.startswith("##"):
                    break
                elif cur_s.startswith("[卡片]") or cur_s.startswith("[图表]"):
                    break
                else:
                    if table_lines:
                        table_lines[-1] = table_lines[-1].rstrip("|").rstrip() + " " + cur_s
                    i += 1
            out.append(_md_table_to_html(table_lines, styles, in_row=in_row))
            styles = None
            continue
        if stripped.startswith("!["):
            from .raster_evidence import parse_image

            image = parse_image(stripped)
            if image:
                label, uri, _ = image
                out.append(f'<figure><img src="{_e(uri)}" alt="{_e(label)}" style="max-width:100%;height:auto">'
                           f'<figcaption>{_e(label)}</figcaption></figure>')
                i += 1
                continue
        if stripped.startswith("## "):
            out.append(f"<h3>{_e(stripped[3:])}</h3>")
        elif stripped.startswith("# "):
            out.append(f"<h2>{_e(stripped[2:])}</h2>")
        elif stripped.startswith("[图表]"):
            out.append(f'<div class="chart-placeholder">{_e(stripped)}</div>')
        elif stripped.startswith("[卡片]"):
            out.append(f'<div class="chart-placeholder">{_e(stripped)}</div>')
        elif stripped.startswith("> "):
            out.append(f"<blockquote>{_e(stripped[2:])}</blockquote>")
        else:
            protected: dict[str, str] = {}

            def _protect_small(m):
                ph = f"%%SMALL_{len(protected)}%%"
                protected[ph] = m.group(0)
                return ph

            from .raster_evidence import INLINE_MARKER

            stripped = stripped.removesuffix(INLINE_MARKER)
            text = re.sub(r"<small[^>]*>.*?</small>", _protect_small, stripped, flags=re.DOTALL)
            escaped = _e(text)
            for ph, orig in protected.items():
                escaped = escaped.replace(ph, orig)
            html_line = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
            out.append(f"<p>{html_line}</p>")
        i += 1
    return "".join(out)

