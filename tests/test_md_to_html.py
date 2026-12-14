from __future__ import annotations

from terminator.render.md_to_html import _md_to_html


def test_table_followed_by_card_placeholder_not_merged():
    md = "| a | b |\n| --- | --- |\n| 1 | 2 |\n[卡片] 借阅TOP5摘录卡片（HTML端渲染）\n"
    html = _md_to_html(md)
    assert html.count("<td>") == 2
    assert '<div class="chart-placeholder">[卡片]' in html
    assert "[卡片]" not in html.split("<div")[0]


def test_chart_placeholder_line():
    md = "[图表] 数据来源分布饼图\n"
    html = _md_to_html(md)
    assert '<div class="chart-placeholder">[图表] 数据来源分布饼图</div>' in html


def test_table_has_data_table_class_and_colgroup():
    md = "| 标签 | 数量 |\n| --- | ---: |\n| 借阅 | 10 |\n"
    html = _md_to_html(md)
    assert 'class="data-table" style="table-layout:fixed"' in html
    assert "<colgroup>" in html
    assert "<thead>" in html and "<tbody>" in html


def test_bold_and_heading():
    md = "## 章节\n\n**粗体**文本\n"
    html = _md_to_html(md)
    assert "<h3>章节</h3>" in html
    assert "<strong>粗体</strong>" in html


def test_small_tag_not_escaped():
    md = '<small style="color:#888">注：占比</small>\n'
    html = _md_to_html(md)
    assert '<small style="color:#888">注：占比</small>' in html
    assert "&lt;small" not in html


def test_html_escaping():
    md = "| a |\n| --- |\n| <b>x</b> |\n"
    html = _md_to_html(md)
    assert "&lt;b&gt;x&lt;/b&gt;" in html

