from types import SimpleNamespace

from terminator.render.md_to_html import _md_to_html
from terminator.render.table_section import render_table_section
from terminator.render.table_sparklines import sort_sparks, spark_extent, spark_points, spark_rule, spark_values


RULE = {"fields": ["p1", "p2", "p3"], "scale": "column", "order": "latest_desc"}
ROWS = [{"name": "甲", "p1": 1, "p2": 3, "p3": 2}, {"name": "乙", "p1": 10, "p3": 30},
        {"name": "空"}, {"name": "丙", "p2": 4}]


def test_periods_and_sort_preserve_row_identity_and_null_gaps():
    values = [spark_values(row, RULE) for row in ROWS]
    assert spark_extent(values) == (1, 30)
    a = spark_points(values[0], (1, 30))
    b = spark_points(values[1], (1, 30))
    assert a[0][1] > a[1][1] < a[2][1]
    assert b[1] is None and b[0][1] < a[1][1]
    assert spark_points([4], (4, 4)) == [[50, 12]]
    assert spark_points([0, 0, 0], (0, 0)) == [[4, 12], [50, 12], [96, 12]]
    assert spark_points([None, None], None) == []
    assert [row["name"] for row in sort_sparks(ROWS, RULE)] == ["乙", "丙", "甲", "空"]
    assert spark_rule({"sparkline": {**RULE, "fields": ["p1", "p1"]}}) is None
    assert spark_rule({"sparkline": {**RULE, "order": None}}) is None
    assert spark_rule({"sparkline": RULE, "threshold": 4}) is None


def test_table_export_sort_filter_gaps_and_text_fallback():
    table = {"type": "table", "metric": "sample", "rows": "items", "columns": [
        {"key": "name", "label": "对象"}, {"key": "p3", "label": "走势", "sparkline": RULE},
    ]}
    def render(target, override=None):
        return render_table_section(
            {"sample": {"items": ROWS}}, {}, SimpleNamespace(id="report", title="趋势"),
            {"_output_target": target, "sections": {"report": {"blocks": [{**table, **(override or {})}]}}},
        )
    html = _md_to_html(render("html"))
    assert html.index("乙") < html.index("丙") < html.index("甲") < html.index("无趋势数据")
    assert html.count("<circle ") == 3 and html.count("<polyline ") == 1
    filtered = _md_to_html(render("html", {"row_filter": {"key": "name", "op": "contains", "value": "乙"}}))
    assert "乙" in filtered and "甲" not in filtered and filtered.count("<circle ") == 2
    assert "<polyline " not in filtered
    for format in ("docx", "markdown"):
        output = render(format)
        assert "首值 10（p1）；末值 30（p3）" in output and "首值 1（p1）；末值 2（p3）" in output
        assert "无趋势数据" in output and "[表格展示]" not in output
