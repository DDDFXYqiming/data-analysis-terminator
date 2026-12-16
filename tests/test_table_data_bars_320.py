from types import SimpleNamespace

import pytest

from terminator.render.md_to_html import _md_to_html
from terminator.render.table_data_bars import bar_cell, bar_range
from terminator.render.table_section import render_table_section


def _render(rows, bar=None, target="markdown", **config):
    col = {"key": "amount", "label": "净额"}
    if bar is not None:
        col["data_bar"] = bar
    block = {
        "type": "table", "metric": "orders", "rows": "items",
        "columns": [{"key": "name", "label": "门店"}, col], **config,
    }
    return render_table_section(
        {"orders": {"items": rows}}, {}, SimpleNamespace(id="section", title="净额"),
        {"sections": {"section": {"blocks": [block]}}, "_output_target": target},
    )


def test_numeric_contract_has_real_zero_and_honest_fixed_range_overflow():
    fixed = bar_range({"mode": "fixed", "min": -10, "max": 20}, [])
    assert bar_cell(-10, fixed)[0] == [pytest.approx(100 / 3), 0, pytest.approx(100 / 3), True]
    assert bar_cell("5", fixed)[0][2] == pytest.approx(100 / 6)
    assert bar_cell(25, fixed)[1] == "高于上界"
    assert bar_cell(-11, fixed)[1] == "低于下界"
    assert bar_cell(0, fixed)[0][2] == 0
    for raw in (None, "", " ", True, "1_1", float("inf")):
        assert bar_cell(raw, fixed) is None
    assert bar_range({"mode": "fixed", "min": 0, "max": 0}, []) is None
    assert bar_cell(0, bar_range({"mode": "auto"}, [0, None, "0"]))[0] == [0, 0, 0, False]
    assert bar_cell(1e308, (-1e308, 1e308))[0] == [50, 50, 50, False]


def test_html_export_draws_bar_and_other_formats_keep_exact_display_values():
    rows = [{"name": name, "amount": value} for name, value in
            [("甲", -10), ("乙", 0), ("丙", 5), ("丁", None), ("戊", 25)]]
    config = {"mode": "fixed", "min": -10, "max": 20}
    html = _md_to_html(_render(rows, config, target="html"))
    assert html.count('class="data-bar-cell"') == 4
    assert html.count('class="data-bar-fill') == 3
    assert 'data-bar-fill is-negative' in html
    assert 'width:16.6666667%' in html
    assert '25（高于上界）' in html
    assert '[表格数据条]' not in html
    for target in ("markdown", "docx"):
        text = _render(rows, config, target=target)
        assert "| 甲 | -10 |" in text and "| 戊 | 25（高于上界） |" in text
        assert "不绘制色条" in text and "[表格数据条]" not in text
    plain = _md_to_html(_render(rows, target="html"))
    assert "data-bar-cell" not in plain and "<td>25</td>" in plain


def test_automatic_range_uses_only_rendered_rows_after_filter_and_limit():
    rows = [{"name": name, "amount": value} for name, value in
            [("隐藏", -1000), ("乙", 10), ("丙", 20), ("限行外", 100)]]
    html = _md_to_html(_render(
        rows, {"mode": "auto"}, target="html",
        row_filter={"key": "amount", "op": "gte", "value": 1}, limit=2,
    ))
    assert "隐藏" not in html and "限行外" not in html
    assert "width:50.0%" in html and "width:100.0%" in html
    assert "含显示的小计" in html
