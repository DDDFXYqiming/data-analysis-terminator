from __future__ import annotations

from typing import Any


def _render_chapter_nav(payload: dict[str, Any]) -> str:
    links = payload.get("links", [])
    items = ['<a href="#%s">%s</a>' % (l.get("href", ""), l.get("label", "")) for l in links]
    return '<nav class="chapter-nav">%s</nav>' % " | ".join(items)


def _render_metric_cards(payload: dict[str, Any]) -> str:
    metrics = payload.get("metrics", [])
    cards = []
    for m in metrics:
        cards.append(
            '<div class="metric-card"><span class="value">%s</span><span class="label">%s</span></div>'
            % (m.get("value", ""), m.get("label", ""))
        )
    return '<div class="metric-cards">%s</div>' % "".join(cards)


def _render_data_table(payload: dict[str, Any]) -> str:
    headers = payload.get("headers", [])
    rows = payload.get("rows", [])
    th = "".join("<th>%s</th>" % h for h in headers)
    trs = []
    for row in rows:
        tds = "".join("<td>%s</td>" % c for c in row)
        trs.append("<tr>%s</tr>" % tds)
    return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (th, "".join(trs))


def _render_chart_placeholder(payload: dict[str, Any]) -> str:
    chart_type = payload.get("chart_type", "chart")
    return '<div class="chart-placeholder">[%s]</div>' % chart_type


def _render_narrative_block(payload: dict[str, Any]) -> str:
    text = payload.get("text", "")
    return '<div class="narrative-block">%s</div>' % text


COMPONENT_REGISTRY = {
    "chapter_nav": _render_chapter_nav,
    "metric_cards": _render_metric_cards,
    "data_table": _render_data_table,
    "echarts_bar": _render_chart_placeholder,
    "echarts_pie": _render_chart_placeholder,
    "narrative_block": _render_narrative_block,
}


def render_component(component_type: str, payload: dict[str, Any] | None = None) -> str:
    renderer = COMPONENT_REGISTRY.get(component_type)
    if renderer is None:
        return "<!-- Unknown component: %s -->" % component_type
    return renderer(payload or {})

