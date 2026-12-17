from pathlib import Path
from types import SimpleNamespace

import pytest

from terminator.render.chart_docx import render_metric_chart
from terminator.render.table_section import render_table_section


@pytest.mark.parametrize("target", ["html", "docx"])
@pytest.mark.parametrize("grouped", [False, True])
def test_line_exports_use_explicit_canvas_labels_without_filling_missing_points(monkeypatch, tmp_path, target, grouped):
    from matplotlib.axes import Axes

    seen = []
    original = Axes.annotate

    def annotate(self, text, xy, *args, **kwargs):
        seen.append((text, xy))
        return original(self, text, xy, *args, **kwargs)

    monkeypatch.setattr(Axes, "annotate", annotate)
    rows = [
        {"period": "2026-01", "store": "A", "paid": 175.75},
        {"period": "2026-02", "store": "A", "paid": 0 if grouped else 136},
    ]
    if grouped:
        rows.append({"period": "2026-02", "store": "B", "paid": 136})
    result = {"trend": {"rows": rows}}
    chart = {"type": "chart", "metric": "trend", "rows": "rows", "label": "period",
             "value": "paid", "title": "Monthly receipts", "chart_type": "line", "unit": "CNY",
             "chart_options": {"values": 1, **({"series_field": "store"} if grouped else {})}}

    def export():
        markdown = render_table_section(result, {}, SimpleNamespace(id="check", title="Period check"), {
            "_output_target": target, "sections": {"check": {"blocks": [chart]}},
        })
        request = next(line for line in markdown.splitlines() if line.startswith("[图表]"))
        path, title = render_metric_chart(request, {"check": result}, tmp_path)
        assert Path(path).is_file() and title == "Monthly receipts"

    export()
    assert ("175.75CNY", (0, 175.75)) in seen
    assert ("136CNY", (1, 136)) in seen
    assert len(seen) == (3 if grouped else 2)
    assert (("0CNY", (1, 0)) in seen) is grouped
    seen.clear()
    chart["chart_options"]["values"] = 0
    export()
    assert seen == []


@pytest.mark.parametrize("grouped", [False, True])
def test_implicit_percentage_unit_matches_canvas(monkeypatch, tmp_path, grouped):
    from terminator.render import chart_docx

    seen = []
    monkeypatch.setattr(chart_docx, "line", lambda *args, **kwargs: seen.append(kwargs) or "line.png")
    result = {"trend": {"rows": [{"period": "2026-01", "group": "A", "share_pct": 12.5}]}}
    group = "|series_field=group" if grouped else ""
    request = f"[图表]trend|rows|period|share_pct|line|Share||values=1{group}"
    assert render_metric_chart(request, {"check": result}, tmp_path)[0] == "line.png"
    assert seen[-1]["show_values"] is True
    assert seen[-1]["unit"] == "%"
