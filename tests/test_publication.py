from types import SimpleNamespace

from terminator.render.blocks import Paragraph, Table
from terminator.render.docx_style import DocxConfig, build_document, render_blocks
from terminator.render.html_report import _render_page
from terminator.render.publication import chart_points, markdown_charts, vector_plot


def test_publication_table_caption_and_width():
    cfg = DocxConfig.from_profile({"render": {"docx": {
        "preset": "formal", "page": {"margin_cm": [2.54, 2.54, 3.17, 3.17]},
        "fonts": {"body": {"size": 16, "line_spacing_pt": 28}},
        "table": {"width": "full", "style": "grid", "line_spacing_pt": 16},
    }}})
    doc = build_document(cfg)
    render_blocks(doc, [Paragraph(text="", lead="表 1-1 数量"),
                        Table(headers=("月份", "数量"), rows=(("六月", "42"),))], cfg)
    assert doc.paragraphs[0].paragraph_format.keep_with_next
    table = doc.tables[0]
    assert abs(sum(col.width.cm for col in table.columns) - 14.66) < .02
    assert table._tbl.xpath("./w:tblPr/w:tblBorders/w:insideH/@w:sz") == ["4"]
    assert table.cell(1, 0).paragraphs[0].paragraph_format.line_spacing.pt == 16
    assert not DocxConfig.from_profile({}).table_full


def test_portable_chart_escapes_labels_and_obeys_limit():
    spec = "a|items|key|count|bar|统计|2|strict_rows=1"
    raw = {"section": {"a": {"items": [{"key": "<b>|一", "count": 0},
                                       {"key": "二", "count": 20}, {"key": "三", "count": 99}]}}}
    points = chart_points(spec, raw)
    assert points == [("<b>|一", 0), ("二", 20)]
    assert "&lt;b&gt;" in vector_plot("bar", points)
    md = markdown_charts("[图表] " + spec, raw)
    assert "&#124;" in md and "99" not in md and "[图表]" not in md
    assert not chart_points(spec + "|pct=1", raw)


def test_standalone_html_has_theme_and_content_wrapper():
    section = SimpleNamespace(renderer="table_section", id="s", title="本期摘要", metrics=[])
    chapter = SimpleNamespace(id="c", title="摘要", number=0, sections=[section])
    runtime = SimpleNamespace(theme={"primary_color": "#126456", "publication":"paper"},
                              content_templates={"sections":{"s":{"blocks":[{"type":"text","text":"一段正文"}]}}},
                              nav_links=lambda _: [])
    html = _render_page("样例", "main", [chapter], {}, {}, runtime)
    assert 'class="section-card-body"' in html and "一段正文" in html
    assert "--accent:#126456" in html and '<body class="paper">' in html
    assert '<h1>摘要</h1>' not in html and 'href="#s"' in html
    assert "@media print" in html and "linear-gradient" not in html



def test_markdown_layouts_keep_facts_and_distinguish_output():
    from terminator.render.publication import markdown_layout
    raw = {"chapter": {"a": {"rows": [{"key": "六月", "count": 5}, {"key": "六月", "count": 7}]}}}
    text = "# 分析报告\n\n## 变化\n\n目标月 12 笔。\n\n[图表] a|rows|key|count|bar"
    for mode in ("report", "brief", "archive"):
        rendered = markdown_layout(text, raw, mode, "2026年6月")
        assert "六月" in rendered and "12" in rendered and "[图表]" not in rendered
        assert ("章节索引" in rendered) == (mode == "archive")
        assert ("> 目标月" in rendered) == (mode == "brief")
        assert ("相对规模" in rendered) == (mode != "brief")
