from math import isnan
from types import SimpleNamespace

from terminator.render import chart_docx
from terminator.render.long_series import align
from terminator.render.table_section import render_table_section


def _rows(*items):
    return [dict(x=x, g=g, n=n) for x, g, n in items]


TREND = _rows(("3月", "西", 6), ("1月", "东", 3), ("1月", "西", 2), ("3月", "东", 5), ("2月", "东", 0))
SHOPS = _rows(("乙", "线上", 5), ("甲", "线上", 8), ("甲", "线下", 3))


def test_union_zero_gap_limit_and_duplicates():
    assert align(TREND, "x", "g", "n", True) == (
        ["1月", "2月", "3月"], {"东": [3, 0, 5], "西": [2, None, 6]}, "")
    assert align(TREND[::-1], "x", "g", "n", True, 2)[1] == {"东": [0, 5], "西": [None, 6]}
    rows = TREND + _rows(("10月", "西", 2), ("10月", "西", -1))
    assert align(rows, "x", "g", "n", True, 1)[1] == {"东": [None], "西": [1]}


def test_missing_sorts_last_and_limit_is_per_category():
    assert align(SHOPS, "x", "g", "n", False, 1, "asc", "线下")[0] == ["甲"]
    both = SHOPS + _rows(("乙", "线下", -2))
    assert align(both, "x", "g", "n", False, 0, "asc", "线下")[1] == {"线上": [5, 8], "线下": [-2, 3]}
    assert align(both, "x", "g", "n", False, 1, "desc")[1] == {"线上": [8], "线下": [3]}
    assert "排序系列" in align(both, "x", "g", "n", False, 1, "desc", "未知")[2]


def test_report_placeholder_and_markdown_preserve_missing(monkeypatch, tmp_path):
    raw = {"sample": {"rows": SHOPS}}
    chart = {"type": "chart", "metric": "sample", "rows": "rows", "label": "x",
             "value": "n", "chart_type": "bar", "chart_options": {"series_field": "g"}}

    def render(target):
        return render_table_section(raw, {}, SimpleNamespace(id="sec", title="门店"), {
            "_output_target": target, "sections": {"sec": {"blocks": [chart]}}})

    md = render("markdown")
    assert "乙 · 线上：5.0；线下：缺失" in md and "[图表]" not in md
    seen = []
    monkeypatch.setattr(chart_docx, "bar", lambda *args, **kwargs: seen.append(args) or "test.png")
    for target in ("docx", "html"):
        spec = next(line for line in render(target).splitlines() if line.startswith("[图表]"))
        assert chart_docx.render_metric_chart(spec, {"chapter": raw}, tmp_path)[0] == "test.png"
        assert seen[-1][0] == ["乙", "甲"]
        assert isnan(seen[-1][1]["线下"][0]) and seen[-1][1]["线上"] == [5, 8]
        assert seen[-1][5] is False


def test_existing_multi_value_line_survives_report_serialization(monkeypatch, tmp_path):
    raw = {"sample": {"rows": [{"month": "3月", "east": 5, "west": 6}]}}
    chart = {"type": "chart", "metric": "sample", "rows": "rows", "label": "month",
             "value": ["east", "west"], "chart_type": "line"}
    md = render_table_section(raw, {}, SimpleNamespace(id="sec", title="旧图"), {
        "_output_target": "docx", "sections": {"sec": {"blocks": [chart]}}})
    spec = next(line for line in md.splitlines() if line.startswith("[图表]"))
    seen = []
    monkeypatch.setattr(chart_docx, "line", lambda *args, **kwargs: seen.append(args) or "test.png")
    assert chart_docx.render_metric_chart(spec, {"chapter": raw}, tmp_path)[0] == "test.png"
    assert seen[0][1] == {"east": [5], "west": [6]}
