from __future__ import annotations

import re
import shutil
import subprocess

import pytest
from docx import Document
from docx.oxml.ns import qn

from terminator.api.profiles_io import write_profile
from terminator.render.blocks import Table, markdown_to_blocks
from terminator.render.docx_report import render_all_docx
from terminator.render.docx_style import DocxConfig, _segment_ranges, build_document, render_blocks
from terminator.render.table_section import _table

COLUMNS = (
    ("marker", "行标记", 1.65), ("region", "区域", 1.55), ("level", "级别", 1.35),
    ("scope", "类别", 1.55), ("owner", "处置组", 1.55), ("description", "中文处置说明XYZ", 6.25),
    ("ending", "行尾码", 1.4), ("total", "笔数", 1.7),
)
TITLE = "三月治理宽表"
PHRASE = "跨部门核对分类、地区和分组，及时保留核验意见与原始资料。"
ONE_LONG = "全行保留中文长说明："
LONG_TEXT = ONE_LONG + "".join(f"L{j:02} {PHRASE}" for j in range(31))
WIDTH = 17
FORMAL_NAMES = {"docx": "word-long.docx", "html": "word-long.html", "markdown": "word-long.md"}


def rows():
    return [
        {"marker": f"R{i:02}", "region": "东区" if i <= 15 else "西区", "level": "二级",
         "scope": "采购", "owner": "处置中心", "description": LONG_TEXT if i == 16 else ONE_LONG + PHRASE * 3,
         "ending": f"Z{i:02}", "total": 1}
        for i in range(1, 32)
    ]


def table_config():
    columns = []
    for i, (key, label, width) in enumerate(COLUMNS):
        entry = {"key": key, "label": label, "width": width}
        if i in (2, 3, 4):
            entry["header_group"] = "复核分类"
        columns.append(entry)
    return {"type": "table", "metric": "wide", "title": TITLE, "rows": "items", "limit_unbounded": True,
            "sort": "marker", "columns": columns, "source_note": "数据来源：合成工作簿"}


def parts(*, enabled=True):
    data_fields = [key for key, _, _ in COLUMNS if key != "total"]
    return {
        "data": {"engine": "duckdb", "adapter": "field_pool", "dataset_id": "ds_" + "1" * 32,
                 "field_types": {key: "string" for key in data_fields}, "required_fields": data_fields},
        "metrics": {"metrics": [{"id": "wide", "module": "aggregate",
                                 "dimensions": [{"key": n, "field": n} for n in data_fields if n != "owner"],
                                 "measures": [{"key": "owner", "op": "count"}, {"key": "total", "op": "count"}]}]},
        "report": {"title": "虚构长篇月报", "heading_titles": "plain-v2", "chapters": [
            {"id": "c1", "number": 1, "title": "质量基线", "sections": [
                {"id": "s1", "title": "总体口径", "renderer": "table_section"}]},
            {"id": "c2", "number": 2, "title": "复核分组", "sections": [
                {"id": "s2", "title": "重点长表", "renderer": "table_section", "metrics": ["wide"]}]},
        ], "outputs": {k: [{"key": k, "filename": v}] for k, v in FORMAL_NAMES.items()}},
        "render": {
            "numbering": {"enabled": True},
            "docx": {"preset": "formal", "page": {"size": "A4", "margin_cm": [2, 2, 2, 2]},
                     "fonts": {"body": {"asiatype": "Noto Serif CJK SC", "latin": "Liberation Serif",
                                        "size": 16, "line_spacing_pt": 28, "first_line_chars": 2}},
                     "table": {"width": "full", "font_size": 11, "line_spacing_pt": 16,
                               "repeat_header_row": True, "repeat_table_context": enabled}},
            "content_templates": {"sections": {
                "s1": {"blocks": [{"type": "text", "text": "先核对正式资料"},
                                  {"type": "text", "text": "正文中文与版式测试段落。" * 30}]},
                "s2": {"blocks": [table_config(), {"type": "text", "text": "以上仅为脱敏合成资料"}]},
            }},
            "ledgers": {"checks": {"metric": "wide", "sheets": [
                {"sheet_name": "长表底表", "columns": [{"key": "marker"}, {"key": "description"}, {"key": "total"}]},
            ]}},
            "ledger_filename": "word-long-ledger.xlsx",
        },
    }


def word(tmp_path, enabled=True):
    name = tmp_path / "fixture"
    name.mkdir()
    write_profile(name, parts(enabled=enabled))
    raw = {"wide": {"items": rows(), "total": 31}}
    outputs = render_all_docx({"raw": raw, "metric_results": raw}, {}, tmp_path / "out", str(name))
    return outputs["docx"]


def test_docx_caption_metadata_does_not_change_markdown_or_html():
    src = {"items": rows(), "total": 31}
    block = table_config()
    for other in ["markdown", "html"]:
        lines = _table(src, block, target=other)
        assert lines[0] == f"**{TITLE}**"
        assert '"caption"' not in "\n".join(lines)
    word_table = next(b for b in markdown_to_blocks("\n".join(_table(src, block, target="docx"))) if isinstance(b, Table))
    assert word_table.caption == TITLE
    assert len(word_table.rows) == 31


def test_native_long_table_repeats_context_and_preserves_overflowing_text(tmp_path):
    doc = Document(word(tmp_path))
    table = doc.tables[0]
    normal = doc.styles["Normal"]
    assert normal.font.size.pt == 16
    assert normal.element.get_or_add_rPr().find(qn("w:rFonts")).get(qn("w:eastAsia")) == "Noto Serif CJK SC"
    assert normal.paragraph_format.line_spacing.pt == 28
    assert normal.element.xpath("./w:pPr/w:spacing")[0].get(qn("w:lineRule")) == "exact"
    assert doc.sections[0].left_margin.cm == pytest.approx(2, abs=.003)
    assert all(t in [p.style.name for p in doc.paragraphs] for t in ("Heading 2", "Heading 3"))
    assert len(table.rows) == 34
    assert [bool(r._tr.xpath("./w:trPr/w:tblHeader")) for r in table.rows] == [True, True, True] + [False] * 31
    assert int(table.rows[0].cells[0]._tc.xpath("./w:tcPr/w:gridSpan")[0].get(qn("w:val"))) == 8
    shown = table.cell(0, 0).text
    assert TITLE in shown and "本表展示 31 行" in shown
    assert table.cell(2, 2).text == "级别"
    assert table.cell(1, 2).text == "复核分类"
    assert sum(c.width.cm for c in table.columns) == pytest.approx(WIDTH, abs=.05)
    assert all(row._tr.xpath("./w:trPr/w:cantSplit")[0].get(qn("w:val")) == "false" for row in table.rows[3:])
    assert table.cell(18, 5).text == LONG_TEXT
    assert any("合成工作簿" in p.text for p in doc.paragraphs)
    assert table.cell(33, 6).text == "Z31"


def test_existing_profiles_keep_anchored_caption_without_context(tmp_path):
    doc = Document(word(tmp_path, enabled=False))
    captions = [p for p in doc.paragraphs if TITLE in p.text]
    assert len(captions) == 1 and captions[0].paragraph_format.keep_with_next
    assert "本表展示" not in captions[0].text
    assert len(doc.tables[0].rows) == 33


def render_pdf_report(docx, location):
    soffice, pdftotext = shutil.which("soffice"), shutil.which("pdftotext")
    if not soffice or not pdftotext:
        pytest.skip("Independent DOCX pagination check requires LibreOffice and Poppler")
    args = [soffice, "-env:UserInstallation=" + (location / "lo").as_uri(),
            "--headless", "--convert-to", "pdf", "--outdir", str(location), str(docx)]
    proc = subprocess.run(args, capture_output=True, text=True, timeout=45, check=True)
    target = location / (docx.stem + ".pdf")
    assert target.is_file(), proc.stdout + proc.stderr
    rendered = subprocess.run([pdftotext, "-layout", str(target), "-"], capture_output=True, text=True, check=True).stdout
    pages = [page for page in rendered.split("\f") if page.strip()]
    return pages


def test_libreoffice_actual_page_breaks_repeat_context_and_keep_every_row(tmp_path):
    pages = render_pdf_report(word(tmp_path), tmp_path)
    populated_pages = [p for p in pages if re.search(r"(?:R|Z)\d\d", p)]
    assert len(populated_pages) >= 3, [len(p) for p in pages]
    for page in populated_pages:
        tight = re.sub(r"\s+", "", page)
        assert TITLE in tight and "本表展示31行" in tight and "中文处置说明XYZ" in tight
    for i in range(1, 32):
        assert sum(page.count(f"R{i:02}") for page in pages) == 1
        assert sum(page.count(f"Z{i:02}") for page in pages) == 1
    # The overflowing Chinese row spans physical pages without dropping a line.
    markers = {j: [i for i, text in enumerate(pages) if f"L{j:02}" in text] for j in range(31)}
    assert all(len(found) == 1 for found in markers.values()), markers
    assert markers[0][0] < markers[30][0]
    for page in {i for found in markers.values() for i in found}:
        assert TITLE in re.sub(r"\s+", "", pages[page])


def _doc(tmp_path, *, segment_rows=10, paired=False, repeat=True):
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    config = parts()
    config["render"]["docx"]["table"]["segment_rows"] = segment_rows
    table = config["render"]["content_templates"]["sections"]["s2"]["blocks"][0]
    if paired:
        table["verify_with_ledger"] = "长表底表"
    if not repeat:
        table["repeat_headers"] = False
    write_profile(fixture, config)
    raw = {"wide": {"items": rows(), "total": 31}}
    return render_all_docx({"raw": raw, "metric_results": raw}, {}, tmp_path / "out", str(fixture))["docx"]


def test_native_segment_ranges_have_one_source_note_and_identical_whole_table_width(tmp_path):
    doc = Document(_doc(tmp_path))
    assert len(doc.tables) == 4
    labels = [table.cell(0, 0).text for table in doc.tables]
    assert "续表" not in labels[0] and "续表 2/4" in labels[1] and "续表 4/4" in labels[-1]
    for (start, end), segment in zip([(1,10),(11,20),(21,30),(31,31)], doc.tables):
        assert f"本段第 {start} 至 {end} 行" in segment.cell(0, 0).text
        assert "本表展示 31 行" in segment.cell(0, 0).text
        assert len(segment.rows) == end - start + 4
        assert [bool(row._tr.xpath("./w:trPr/w:tblHeader")) for row in segment.rows[:3]] == [True] * 3
        assert segment.cell(3, 0).text == f"R{start:02}"
        assert segment.cell(len(segment.rows) - 1, 6).text == f"Z{end:02}"
    assert all([c.width for c in table.columns] == [c.width for c in doc.tables[0].columns] for table in doc.tables)
    assert doc.tables[1].cell(8, 5).text == LONG_TEXT
    assert sum("数据来源：合成工作簿" in p.text for p in doc.paragraphs) == 1


@pytest.mark.parametrize("opts", [{"paired": True}, {"repeat": False}, {"segment_rows": 0}, {"segment_rows": 500}])
def test_bound_verification_and_previous_layouts_remain_one_table(tmp_path, opts):
    doc = Document(_doc(tmp_path, **opts))
    assert len(doc.tables) == 1
    assert "本段" not in doc.tables[0].cell(0, 0).text


def test_segment_assignment_keeps_native_vertical_merges_and_link_row_associations():
    original = Table(caption="核对合并数据", headers=("分组","表值"),
                     rows=tuple(("北", f"编号{i}") for i in range(12)),
                     merges=(((4, 3),), ()), keep_next=(6,),
                     display_links=tuple((None, "https://example.com/value") if i == 8 else () for i in range(12)),
                     display_alerts=tuple((False, True) if i == 11 else () for i in range(12)))
    assert _segment_ranges(original, 5) == [(0, 8), (8, 12)]
    cfg = DocxConfig(table_segment_rows=5)
    doc = build_document(cfg)
    render_blocks(doc, [original], cfg)
    first, second = doc.tables
    assert "本段第 1 至 8 行" in first.cell(0, 0).text
    assert "本段第 9 至 12 行" in second.cell(0, 0).text
    first_cells = [row.tc_lst[0].vMerge for row in first._tbl.tr_lst[2:]]
    assert first_cells[4:7] == ["restart", "continue", "continue"]
    assert len(second.rows[2].cells[1]._tc.xpath(".//w:hyperlink")) == 1
    alert = second.rows[-1].cells[1]._tc.xpath(".//w:color")
    assert alert and alert[0].get(qn("w:val")) == "A61D24"


def test_paired_marker_is_word_only():
    cfg = {**table_config(), "verify_with_ledger": "长表底表"}
    result = {"items": rows()}
    for fmt in ("html", "markdown"):
        assert _table(result, cfg, target=fmt) == _table(result, table_config(), target=fmt)
    word = next(b for b in markdown_to_blocks("\n".join(_table(result, cfg, target="docx"))) if isinstance(b, Table))
    assert word.keep_native_table


def test_actual_paginated_segment_retains_cross_page_long_row_and_its_label(tmp_path):
    path = _doc(tmp_path)
    pages = render_pdf_report(path, tmp_path)
    marker_pages = {j: [i for i, text in enumerate(pages) if f"L{j:02}" in text] for j in range(31)}
    assert all(len(found) == 1 for found in marker_pages.values()), marker_pages
    assert marker_pages[0][0] < marker_pages[30][0]
    for i in {p for found in marker_pages.values() for p in found}:
        tight = re.sub(r"\s+", "", pages[i])
        assert TITLE in tight and "续表2/4" in tight and "本段第11至20行" in tight
    for i in range(1, 32):
        assert sum(page.count(f"R{i:02}") for page in pages) == 1
        assert sum(page.count(f"Z{i:02}") for page in pages) == 1
