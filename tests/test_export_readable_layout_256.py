import pytest
from lxml import html

from terminator.render.blocks import BlockRow, ChartPlaceholder, Figure, Heading
from terminator.render.docx_report import _blocks_with_charts
from terminator.render.export_layout import fitted_rows, ratios_for
from terminator.render.md_to_html import _md_to_html


def test_respects_proportions_and_clamps_minima_and_wraps_in_original_order():
    widths = list(fitted_rows([3, 6, 2, 2, 15, 2], [9, 1, 1, 1, 1, 1], 10))
    assert [i for i, _ in widths] == [0, 2, 4, 5]
    assert widths[0][1] == pytest.approx([4, 6])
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


def test_clamp_proportion_and_long_numeric_floor():
    from terminator.render.blocks import Paragraph
    from terminator.render.export_layout import paper_minimum

    assert list(fitted_rows([7.34, 5.94], [3, 2], 16.5))[0][1] == pytest.approx([9.9, 6.6])
    assert list(fitted_rows([2, 2, 2], [1, 9, 1], 12))[0][1] == pytest.approx([2, 8, 2])
    assert [len(widths) for _, widths in fitted_rows([4]*4, [1]*4, 13)] == [2, 2]
    assert paper_minimum([Paragraph("123456789012345678901234567890")]) > 5
    assert [start for start, _ in fitted_rows([7.34, 7.34], [1, 1], 13)] == [0, 1]


def test_chart_orientation_and_legacy_option(tmp_path, monkeypatch):
    from terminator.render import chart_docx

    directions = []
    monkeypatch.setattr(chart_docx, "bar", lambda *args, **kw: directions.append(args[5]) or "ok")
    monkeypatch.setattr("terminator.render.renderers_core._find_metric_data",
                        lambda *_: {"rows": [{"key": "一月", "count": 12}]})
    for kind, opt in (("bar", ""), ("barh", ""), ("bar", "vertical=1"), ("bar", "vertical=0")):
        chart_docx.render_metric_chart(f"m|rows|key|count|{kind}|月份||{opt}", {}, tmp_path)
    assert directions == [False, True, True, False]


def test_landscape_template_uses_actual_inner_width(tmp_path):
    from docx import Document
    from docx.shared import Cm
    from terminator.render.docx_style import DocxConfig, build_document, _text_width

    doc = Document()
    doc.sections[0].page_width = Cm(29.7)
    doc.sections[0].page_height = Cm(21)
    doc.save(tmp_path / "template.docx")
    cfg = DocxConfig(template="template.docx")
    landscape = build_document(cfg, profile_dir=tmp_path)
    assert _text_width(cfg, landscape) == pytest.approx(25.2, abs=.02)
