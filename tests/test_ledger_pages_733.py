from copy import deepcopy
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from openpyxl.utils.cell import range_to_tuple

from terminator.render.artifact_readback import prepare_artifacts, read_artifacts
from terminator.render.ledger_pages import data_pages, page_row_limit
from terminator.render.ledger_rows import MAX_SHEET_DATA_ROWS
from terminator.render.xlsx_ledger import preview_sheet, render_ledger
from terminator.render.ledger_directory import SheetAudit

def readback_fixture(tmp_path):
    cols = [{"key": "code", "label": "代码"}, {"key": "count", "label": "计数", "format": "int"}]
    block = {"type": "table", "title": "分类表", "verify_with_ledger": "分类工作表", "metric": "m",
             "rows": "items", "columns": cols, "limit": 1}
    section = SimpleNamespace(id="s", title="切片", renderer="table_section")
    spec = SimpleNamespace(chapters=[SimpleNamespace(id="c", sections=[section])],
                           markdown_outputs=[SimpleNamespace(key="md", chapter_id=None)],
                           html_outputs=[], docx_outputs=[])
    profile = {"render": {"content_templates": {"sections": {"s": {"blocks": [block]}}},
                          "ledgers": {"counts": {"metric": "m", "sheets": [
                              {"sheet_name": "分类工作表", "rows": "items", "columns": cols}]}}}}
    report = {"metric_results": {"m": {"items": [
        {"code": "001", "count": 0}, {"code": "002", "count": 40}, {"code": "003", "count": 30}]}}}
    prose = tmp_path / "report.md"
    prose.write_text("**表 1-1 分类表**\n\n| 代码 | 计数 |\n| --- | --- |\n| 001 | 0 |\n", encoding="utf-8")
    return profile, spec, report, {"markdown": {"md": prose}, "ledger": {"ledger": tmp_path / "report.xlsx"}}, block


def test_all_returned_rows_write_in_order_with_repeated_headers_and_safe_names(tmp_path):
    title = "O'Brien 月度地区统计" + "长" * 20
    base = title[:31]
    reserved = base[:26] + " (续2)"
    cols = [{"key": "code", "label": "代码"}, {"key": "count", "label": "计数"}]
    primary = {"sheet_name": title, "rows": "items", "page_rows": 2, "limit_unbounded": True, "columns": cols}
    data = {"items": [{"code": f"00{i}", "count": i} for i in range(1, 6)]}
    cfg = {"ledger_directory": True, "ledgers": {"one": {"metric": "m", "sheets": [
        primary, {**primary, "sheet_name": reserved, "page_rows": 5, "limit_unbounded": False, "limit": 1},
    ]}}}
    path = tmp_path / "pages.xlsx"
    render_ledger({"metric_results": {"m": data}}, cfg, path)
    book = load_workbook(path)
    first, second, third = base, base[:26] + " (续3)", base[:26] + " (续4)"
    assert book.sheetnames == ["目录", first, second, third, reserved]
    assert all(len(name) <= 31 for name in book.sheetnames)
    linked_rows = []
    for number, name in enumerate((first, second, third), 2):
        cell = book["目录"].cell(number, 1)
        assert cell.hyperlink.target is None
        sheet, (_, row, _, _) = range_to_tuple(cell.hyperlink.location)
        assert sheet.replace("''", "'") == name and row == 1
        values = list(book[name].values)
        assert values[0] == ("代码", "计数") and len(values) <= 3
        assert all(cell.data_type == "s" for cell in book[name]["A"][1:])
        linked_rows.extend(values[1:])
        assert book["目录"].cell(number, 7).value == len(values) - 1
        assert "未写入全部" not in book["目录"].cell(number, 10).value
    assert linked_rows == [(f"00{i}", i) for i in range(1, 6)]
    assert book["目录"]["H2"].value == 5 and book["目录"]["H3"].value is None
    assert "未写入全部" in book["目录"]["J5"].value  # Genuine config truncation remains distinct.
    audit = SheetAudit(title, "m")
    assert len(preview_sheet(data, primary, audit)[1]) == 5
    assert "将分成 3 张连续工作表" in " ".join(audit.notes)


def test_readback_verifies_all_pages_without_using_directory_and_detects_missing_or_changed_page(tmp_path):
    profile, spec, report, paths, _ = readback_fixture(tmp_path)
    sheet_cfg = profile["render"]["ledgers"]["counts"]["sheets"][0]
    sheet_cfg["page_rows"] = 2
    path = paths["ledger"]["ledger"]
    render_ledger(report, profile["render"], path, full_profile=profile)
    plan = prepare_artifacts(profile, spec, report)
    result = read_artifacts(plan, paths)
    assert all(row["status"] == "verified" for row in result)
    assert result[-1]["rows"] == 3
    original = path.read_bytes()

    book = load_workbook(path)
    book["分类工作表 (续2)"]["B2"] = 31
    book.save(path)
    check = read_artifacts(plan, paths)[-1]
    assert check["status"] == "mismatch" and "第 3 个数据行" in check["reason"]

    path.write_bytes(original)
    book = load_workbook(path)
    book["分类工作表 (续2)"]["B1"] = "另一表头"
    book.save(path)
    check = read_artifacts(plan, paths)[-1]
    assert check["status"] == "mismatch" and "第 2 张工作表" in check["reason"]

    path.write_bytes(original)
    book = load_workbook(path)
    del book["分类工作表 (续2)"]
    book.save(path)
    assert read_artifacts(plan, paths)[-1]["status"] == "mismatch"


def test_ledger_append_never_overflows_when_separator_and_header_consume_remaining_rows(tmp_path):
    profile, _, report, _, block = readback_fixture(tmp_path)
    render = profile["render"]
    first = render["ledgers"]["counts"]["sheets"][0]
    render["ledger_directory"] = True
    first.update(page_rows=4, limit=1)
    routed = deepcopy(block)
    routed.update(type="table", ledger_sheet=first["sheet_name"], ledger_only=True, ledger_append=True, limit=3)
    render["content_templates"]["sections"]["s"]["blocks"] = [routed, routed]
    p = tmp_path / "append.xlsx"
    render_ledger(report, render, p, full_profile=profile)
    book = load_workbook(p)
    name = first["sheet_name"]
    assert book.sheetnames == ["目录", name, f"{name} (续2)", f"{name} (续3)"]
    assert list(book[name].values) == [("代码", "计数"), ("001", 0), (None, None), ("代码", "计数"), ("001", 0)]
    assert list(book[f"{name} (续2)"].values) == [("代码", "计数"), ("002", 40), ("003", 30)]
    assert list(book[f"{name} (续3)"].values) == [("代码", "计数"), ("001", 0), ("002", 40), ("003", 30)]
    assert [book["目录"].cell(i, 1).hyperlink.location.rsplit("!", 1)[-1] for i in range(2, 6)] == ["A1", "A4", "A1", "A1"]


@pytest.mark.parametrize("bad", [None, False, 0, 2.0, "2", MAX_SHEET_DATA_ROWS + 1])
def test_invalid_capacity_fails_not_a_silent_truncation(bad):
    with pytest.raises(ValueError, match="每张工作表"):
        page_row_limit({"page_rows": bad})


def test_default_is_exact_excel_limit_after_the_header():
    n = page_row_limit({})
    assert n + 1 == 1_048_576
    assert data_pages(n, n) == 1
    assert data_pages(n + 1, n) == 2


def test_word_segments_and_excel_continuations_verify_independently_in_one_report(tmp_path):
    from docx import Document

    from terminator.render.blocks import Table
    from terminator.render.docx_style import DocxConfig, build_document, render_blocks

    profile, spec, report, paths, block = readback_fixture(tmp_path)
    block["limit"] = 6
    report["metric_results"]["m"]["items"] = [{"code": f"ID{i:02}", "count": i} for i in range(8)]
    profile["render"]["ledgers"]["counts"]["sheets"][0]["page_rows"] = 2
    spec.markdown_outputs = []
    spec.docx_outputs = [SimpleNamespace(key="word", chapter_id=None)]
    word_path = tmp_path / "report.docx"
    paths["docx"] = {"word": word_path}
    plan = prepare_artifacts(profile, spec, report)
    expected = plan.tables[0]
    cfg = DocxConfig(table_segment_rows=5, repeat_table_context=True)
    word = build_document(cfg)
    render_blocks(word, [Table(caption="表 1-1 分类表", headers=tuple(expected.body_head),
                               rows=tuple(map(tuple, expected.body_rows)))], cfg)
    word.save(word_path)
    excel_path = paths["ledger"]["ledger"]
    render_ledger(report, profile["render"], excel_path)
    assert len(Document(word_path).tables) == 2
    assert len(load_workbook(excel_path).sheetnames) == 4

    def statuses():
        return [(r["format"], r["status"], r["rows"]) for r in read_artifacts(plan, paths)]

    assert statuses() == [("docx", "verified", 6), ("xlsx", "verified", 8)]
    word = Document(word_path)
    word_source = word_path.read_bytes()
    word.tables[1]._tbl.getparent().remove(word.tables[1]._tbl)
    word.save(word_path)
    assert statuses() == [("docx", "mismatch", 6), ("xlsx", "verified", 8)]
    word_path.write_bytes(word_source)
    book = load_workbook(excel_path)
    del book["分类工作表 (续3)"]
    book.save(excel_path)
    assert statuses() == [("docx", "verified", 6), ("xlsx", "mismatch", 0)]
