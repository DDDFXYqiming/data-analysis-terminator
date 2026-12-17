from types import SimpleNamespace

from terminator.render.chart_docx import render_metric_chart
from terminator.render.mixed_charts import mixed
from terminator.render.table_section import render_table_section

COMBO = dict(chart_type="combo", mixed_label="month", mixed_a="orders", mixed_b="rate",
             mixed_a_unit="单", mixed_b_scale="ratio")
PARETO = dict(chart_type="pareto", mixed_label="name", mixed_a="count", pareto_complete=True)
ROWS = [dict(name="乙", count=30, cumulative=.80), dict(name="丁", count=5, cumulative=1),
        dict(name="甲", count=50, cumulative=.50), dict(name="丙", count=15, cumulative=.95)]


def test_combo_has_stable_explicit_axes_units_and_line_gaps():
    data = {"rows": [dict(month="一月", orders=1, rate=.20), dict(month="二月", orders=2)]}
    x = mixed(data, COMBO)
    assert [(s["axis"], s["kind"], s["unit"], s["values"]) for s in x["series"]] == [
        (0, "bar", "单", [1, 2]), (1, "line", "%", [20, None])]
    assert mixed(data, {**COMBO, "mixed_b_axis": "left"})["problem"]
    data["rows"][0]["rate"] = 20
    assert mixed(data, {**COMBO, "mixed_b_scale": "percent"})["series"][1]["values"] == [20, None]


def test_pareto_targets_and_denominators():
    data = {"rows": ROWS}
    x = mixed(data, PARETO)
    assert x["labels"] == list("甲乙丙丁") and x["cross"] == 1
    assert x["series"][1]["values"] == [50, 80, 95, 100]
    assert mixed(data, {**PARETO, "pareto_threshold": 90})["cross"] == 2
    visible = mixed(data, {**PARETO, "limit": 2, "pareto_threshold": 90})
    assert visible["cross"] == -1 and visible["series"][1]["values"] == [50, 80]
    assert "90% 未在可见范围内达标" in visible["note"]
    top = {"rows": ROWS[::2], "truncated": True, "count": 100}
    assert mixed(top, PARETO)["series"][1]["values"] == [None, None]
    assert mixed(top, {**PARETO, "pareto_total": "count"})["series"][1]["values"] == [50, 80]
    assert mixed(top, {**PARETO, "pareto_rate": "cumulative", "pareto_rate_scale": "ratio"})["series"][1]["values"] == [50, 80]
    assert "总量为零" in mixed({"rows": [dict(name="甲", count=0)]}, PARETO)["note"]


def test_static_image_dispatch_and_values_are_shared(monkeypatch, tmp_path):
    from terminator.render import chart_docx
    raw = {"m": {"rows": ROWS}}
    block = dict(type="chart", metric="m", **PARETO, limit=2, pareto_threshold=90)
    def render(target):
        return render_table_section(raw, {}, SimpleNamespace(id="s", title="核对"),
                                    {"_output_target": target, "sections": {"s": {"blocks": [block]}}})
    md = render("markdown")
    assert "| 乙 | 30 | 80% |" in md and "90% 未在可见范围内达标" in md
    assert "| 丙 |" not in md and "[图表]" not in md
    calls = []
    monkeypatch.setattr(chart_docx, "_mixed_chart", lambda *args: calls.append(args) or "ok.png")
    for target in ("html", "docx"):
        spec = next(line for line in render(target).splitlines() if line.startswith("[图表]"))
        assert render_metric_chart(spec, {"ch": raw}, tmp_path)[0] == "ok.png"
    assert calls[0] == calls[1]
