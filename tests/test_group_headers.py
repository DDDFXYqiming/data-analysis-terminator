from terminator.render.blocks import Table, markdown_to_blocks
from terminator.render.docx_style import DocxConfig, _write_table, build_document
from terminator.render.table_section import _table


def render(data, block, repeat=True):
    text = "\n".join(_table(data, block, target="docx"))
    table = next(b for b in markdown_to_blocks(text) if isinstance(b, Table))
    cfg = DocxConfig(repeat_header_row=repeat, margin_cm=(3, 4, 2, 2))
    doc = build_document(cfg)
    _write_table(doc, table, cfg)
    return doc.tables[0]


def test_header_span_and_repeat_override():
    data = dict(items=[dict(name="甲", a=30, b=3, c=2, d=16)])
    block = dict(columns=[dict(key="name"), dict(key="c", header_group="上期", header_hidden=True),
                          dict(key="d", label="金额", header_group="上期"),
                          dict(key="b", label="数量", header_group="本期"),
                          dict(key="a", label="金额", header_group="本期")])
    t = render(data, block)
    assert [c.text for c in t.rows[0].cells] == ["name", "上期", "本期", "本期"]
    assert [c.text for c in t.rows[2].cells] == ["甲", "16", "3", "30"]
    assert [bool(r._tr.xpath("./w:trPr/w:tblHeader")) for r in t.rows] == [True, True, False]
    assert not render(data, dict(block, repeat_headers=False))._tbl.xpath(".//w:tblHeader")
    assert len(render(data, {}).rows) == 2
    assert "上期 / 金额 | 本期 / 数量 | 本期 / 金额" in "\n".join(_table(data, block))


def test_subtotal_keeps_last_detail_by_role():
    data = dict(items=[dict(region="东", row_kind="detail", store="小计", amount=1),
                       dict(region="东", row_kind="subtotal", amount=1)])
    t = render(data, dict(table_view=dict(mode="groups", total=False)))
    assert t.rows[1].cells[0].paragraphs[0].paragraph_format.keep_with_next
    assert not t.rows[2].cells[0].paragraphs[0].paragraph_format.keep_with_next
