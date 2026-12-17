import pytest
from lxml import html

from terminator.render.blocks import BlockRow, ChartPlaceholder, Figure, Heading
from terminator.render.docx_report import _blocks_with_charts
from terminator.render.export_layout import fitted_rows, ratios_for
from terminator.render.md_to_html import _md_to_html


def test_allocates_minima_then_shares_spare_and_wraps_in_original_order():
    widths = list(fitted_rows([3, 6, 2, 2, 15, 2], [9, 1, 1, 1, 1, 1], 10))
    assert [i for i, _ in widths] == [0, 2, 4, 5]
    assert widths[0][1] == pytest.approx([3.9, 6.1])
    assert widths[1][1] == [5, 5]
    assert widths[2][1] == widths[3][1] == [10]
    assert ratios_for(["nan", "2", float("inf"), -1, "a"], 6) == (1, 2, 1, .1, 1, 1)


def test_html_row_uses_content_floors_and_does_not_attach_marker_to_table():
    source = """[并排开始] 2|1|1
[并排列]
**当期工单** 23
[并排列]
[图表] orders|items|key|count|bar|分布图
[并排列]
| 特别长的中文表头 | 金额 | 日期 |
| --- | ---: | --- |
| 门店 | 123,456,789,012,345,678.90 | 2026-06-30 |
[并排结束]
"""
    root = html.fromstring(_md_to_html(source))
    cells = root.xpath('./div[@class="block-row-cell"]')
    assert [c.find("p") is not None for c in cells] == [True, False, False]
    assert "--block-min:140px;--block-grow:2" == cells[0].attrib["style"]
    assert "--block-min:320px" in cells[1].attrib["style"]
    assert "--block-min:320px" not in cells[2].attrib["style"]
    assert cells[2].xpath('.//td/text()') == ["门店", "123,456,789,012,345,678.90", "2026-06-30"]
    assert "并排" not in root.text_content()


def test_nested_charts_use_original_depth_first_numbering_and_disable_feedback(monkeypatch, tmp_path):
    from terminator.render import docx_report
    first = ChartPlaceholder("[图表] metric|items|key|count|bar|首图")
    second = ChartPlaceholder("[图表] metric|items|key|count|line|并排图")
    third = ChartPlaceholder("[图表] metric|items|key|count|bar|末图")
    monkeypatch.setattr(docx_report, "chart_for_placeholder",
                        lambda marker, *_args: (str(tmp_path/"art.png"), marker.split("|")[-1]))
    inp = [Heading("一、产物"), first, BlockRow(columns=((second,), ())), third]
    result = _blocks_with_charts(inp, {}, tmp_path, True, "2026年6月")
    assert isinstance(result[2].columns[0][0], Figure)
    assert [result[1].caption, result[2].columns[0][0].caption, result[3].caption] == [
        "图1-1 首图（2026年6月）", "图1-2 并排图（2026年6月）", "图1-3 末图（2026年6月）",
    ]
    disabled = _blocks_with_charts(inp, {}, tmp_path, False)
    assert disabled[2].columns[0][0].text == "并排图：本报告未启用图表。"
