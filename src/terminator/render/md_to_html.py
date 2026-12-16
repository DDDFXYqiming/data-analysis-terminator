from __future__ import annotations

import html
import json
import re
from typing import Any


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _bar_td(text: str, bar: Any) -> str:
    if not isinstance(bar, list) or len(bar) != 4 or not isinstance(bar[3], bool):
        return f"<td>{_e(text)}</td>"
    zero, left, width, negative = bar
    if any(type(n) not in (float, int) or not 0 <= n <= 100 for n in (zero, left, width)):
        return f"<td>{_e(text)}</td>"
    if left + width > 100.000001:
        return f"<td>{_e(text)}</td>"
    fill = ""
    if width:
        negative_class = " is-negative" if negative else ""
        fill = f'<span aria-hidden="true" class="data-bar-fill{negative_class}" style="left:{left}%;width:{width}%"></span>'
    return (
        '<td class="data-bar-cell"><div class="data-bar-track">'
        f'<span aria-hidden="true" class="data-bar-zero" style="left:{zero}%"></span>{fill}'
        f'<span class="data-bar-value">{_e(text)}</span></div></td>'
    )


def _md_table_to_html(lines: list[str], bars: list | None = None) -> str:
    if len(lines) < 2:
        return ""
    headers = [h.strip() for h in lines[0].strip("|").split("|")]
    rows = []
    for line in lines[2:]:
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == len(headers):
            rows.append(cells)

    col_lens = [max(len(h), 2) for h in headers]
    total = sum(col_lens)
    col_pcts = []
    for cl in col_lens:
        pct = max(8, round(cl / total * 100, 1))
        col_pcts.append(pct)
    diff = sum(col_pcts) - 100
    if diff != 0:
        max_idx = col_pcts.index(max(col_pcts))
        col_pcts[max_idx] = max(8, col_pcts[max_idx] - diff)

    html_out = ['<table class="data-table" style="table-layout:fixed">']
    html_out.append("<colgroup>")
    html_out.append("".join(f'<col style="width:{p}%">' for p in col_pcts))
    html_out.append("</colgroup>")
    html_out.append("<thead><tr>")
    html_out.append("".join(f"<th>{_e(h)}</th>" for h in headers))
    html_out.append("</tr></thead><tbody>")
    for row_index, row in enumerate(rows):
        layout = bars[row_index] if bars is not None and row_index < len(bars) else None
        html_out.append("<tr>" + "".join(
            _bar_td(c, layout[i] if isinstance(layout, list) and i < len(layout) else None)
            for i, c in enumerate(row)
        ) + "</tr>")
    html_out.append("</tbody></table>")
    return "".join(html_out)


def _md_to_html(md: str) -> str:
    lines = md.split("\n")
    out = []
    row_cell_open = False
    bars = None
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("[并排开始]"):
            raw = stripped.replace("[并排开始]", "", 1).strip()
            ratios = []
            for part in raw.split("|"):
                try:
                    ratios.append(max(0.1, float(part)))
                except (TypeError, ValueError):
                    ratios.append(1.0)
            columns = " ".join("%gfr" % value for value in ratios) or "1fr"
            out.append('<div class="block-row" style="grid-template-columns:%s">' % columns)
            row_cell_open = False
            i += 1
            continue
        if stripped == "[并排列]":
            if row_cell_open:
                out.append("</div>")
            out.append('<div class="block-row-cell">')
            row_cell_open = True
            i += 1
            continue
        if stripped == "[并排结束]":
            if row_cell_open:
                out.append("</div>")
            out.append("</div>")
            row_cell_open = False
            i += 1
            continue
        if stripped.startswith("[表格数据条] ") and i + 2 < len(lines) and all(
            line.strip().startswith("|") for line in lines[i + 1:i + 3]
        ):
            try:
                raw = json.loads(stripped[len("[表格数据条] "):])
                bars = raw if isinstance(raw, list) else None
            except (ValueError, RecursionError):
                bars = None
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
            out.append(_md_table_to_html(table_lines, bars))
            bars = None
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

            text = re.sub(r"<small[^>]*>.*?</small>", _protect_small, stripped, flags=re.DOTALL)
            escaped = _e(text)
            for ph, orig in protected.items():
                escaped = escaped.replace(ph, orig)
            html_line = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
            out.append(f"<p>{html_line}</p>")
        i += 1
    return "".join(out)

