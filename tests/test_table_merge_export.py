from io import BytesIO

import pytest
from docx import Document
from lxml import html

from terminator.render.blocks import BlockRow, Table, markdown_to_blocks
from terminator.render.docx_style import DocxConfig, build_document, render_blocks
from terminator.render.md_to_html import _md_to_html
from terminator.render.table_section import _table, table_labels


def word_table(markdown):
    document = Document()
    render_blocks(document, markdown_to_blocks(markdown), DocxConfig())
    stream = BytesIO()
    document.save(stream)
    return Document(stream).tables[0]


def test_export_keeps_literal_pipes_amounts_and_subtotals():
    items = [
        {"region": "东", "store": name, "amount": index, "row_type": "detail"}
        for index, name in enumerate(["一|店", "一|店", "小计", "二", "二"], 100)
    ]
    block = {"columns": [
        {"key": "region", "merge": True}, {"key": "store", "merge": True}, {"key": "amount"},
    ]}
    outputs = {target: "\n".join(_table({"items": items}, block, target=target))
               for target in ("html", "docx", "markdown")}
    table = html.fromstring(_md_to_html(outputs["html"]))
    assert [row[-1].text for row in table.xpath(".//tbody/tr")] == ["100", "101", "102", "103", "104"]
    assert table.xpath(".//td/@rowspan") == ["2"] * 4
    assert table.xpath(".//td[@rowspan]/text()") == ["东", "一|店", "东", "二"]
    word = word_table(outputs["docx"])
    assert [[cell.text for cell in row.cells] for row in word.rows[1:]] == [
        ["东", row["store"], str(row["amount"])] for row in items
    ]
    assert len(word._tbl.xpath(".//w:vMerge[@w:val='restart']")) == 4
    assert not word.rows[3]._tr.xpath(".//w:vMerge")
    assert outputs["markdown"].count(r"一\|店") == 2
    assert "[表格展示]" not in outputs["markdown"]


def test_table_header_and_cell_escapes_round_trip():
    lines = _table({"items": [{"name": "南|西|北", "price": 34}]}, {
        "columns": [{"key": "name", "label": "区|店"}, {"key": "price"}],
    })
    assert table_labels(lines) == ["区|店", "price"]
    text = "\n".join(lines)
    assert html.fromstring(_md_to_html(text)).xpath(".//th/text()") == ["区|店", "price"]
    parsed = markdown_to_blocks(text)[0]
    assert parsed.headers == ("区|店", "price")
    assert parsed.rows == (("南|西|北", "34"),)


@pytest.mark.parametrize("runs", ["[[[0,3]]]", "[[[-1,2]]]", "[[[0,2,1]]]", "[[1]]", "[[],[[0,2]]]"])
def test_invalid_merges_never_hide_rows_or_overrun_table(runs):
    text = '[表格展示] {"merges":' + runs + '}\n| 名称 |\n| --- |\n| 甲 |\n| 乙 |'
    assert html.fromstring(_md_to_html(text)).xpath(".//td/text()") == ["甲", "乙"]
    word = word_table(text)
    assert not word._tbl.xpath(".//w:vMerge")


def test_tall_multicolumn_merge_writes_physical_cells(monkeypatch):
    from docx.table import _Row

    getter = _Row.cells.fget
    visits = 0

    def cells(row):
        nonlocal visits
        visits += 1
        return getter(row)

    monkeypatch.setattr(_Row, "cells", property(cells))
    count = 40
    block = Table(headers=("区域", "门店", "金额"), rows=tuple(("东", "甲", index) for index in range(count)),
                  merges=(((0, count),), ((0, count),)))
    document = Document()
    render_blocks(document, [block], DocxConfig())
    assert len(document.tables[0]._tbl.xpath(".//w:vMerge")) == count * 2
    assert visits <= 2 * (count + 1)


def test_locked_widths_fit_the_page_and_split_containers():
    config = DocxConfig(margin_cm=(2, 2, 2, 2))
    document = build_document(config)
    wide = Table(headers=("项目",) * 12, rows=(("甲",) * 12,), lock_widths=(2,) * 12)
    short = Table(headers=("名称", "金额"), rows=(("一", "100"),), lock_widths=(2, 3))
    render_blocks(document, [wide, short,
                             BlockRow(columns=((wide,), (wide,)), ratios=(1, 2)),
                             BlockRow(columns=((short,), (short,)), ratios=(1, 2))], config)
    full, locked, first_wide, second_wide, split = document.tables
    assert sum(column.width.cm for column in full.columns) == pytest.approx(17, abs=0.03)
    assert [column.width.cm for column in locked.columns] == pytest.approx([2, 3], abs=0.01)
    assert not any("列宽提示" in paragraph.text for paragraph in document.paragraphs)
    # Individually overwide tables get a full-width row, not two unusable half-width cells.
    for table in (first_wide, second_wide):
        assert sum(column.width.cm for column in table.columns) == pytest.approx(17, abs=0.03)
    assert len(split.columns) == 2
    for cell in split.rows[0].cells:
        width = sum(column.width.cm for column in cell.tables[0].columns)
        assert width <= cell.width.cm - 0.22


def test_html_wide_table_shares_one_available_width():
    columns = [{"key": str(index)} for index in range(16)]
    content = _md_to_html("\n".join(_table({"items": [{}]}, {"columns": columns}, target="html")))
    widths = html.fromstring(content).xpath(".//col/@style")
    assert len(widths) == len(columns)
    assert sum(float(width.split(":")[1].rstrip("%")) for width in widths) == pytest.approx(100, abs=0.01)
