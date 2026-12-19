from pathlib import Path
from types import SimpleNamespace

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from openpyxl import Workbook, load_workbook

from terminator.render.artifact_readback import prepare_artifacts, read_artifacts
from terminator.report_findings import recorded_review, summarize


def fixture(tmp_path):
    cols = [{"key": "code", "label": "代码"}, {"key": "count", "label": "计数", "format": "int"}]
    block = {"type": "table", "title": "分类表", "verify_with_ledger": "分类工作表", "metric": "m",
             "rows": "items", "columns": cols, "limit": 1}
    section = SimpleNamespace(id="s", title="切片", renderer="table_section")
    specs = SimpleNamespace(chapters=[SimpleNamespace(id="c", sections=[section])],
                            markdown_outputs=[SimpleNamespace(key="md", chapter_id=None)],
                            html_outputs=[SimpleNamespace(key="html", chapter_id=None)],
                            docx_outputs=[SimpleNamespace(key="docx", chapter_id=None)])
    profile = {"render": {
        "content_templates": {"sections": {"s": {"blocks": [block]}}},
        "ledgers": {"counts": {"metric": "m", "sheets": [
            {"sheet_name": "分类工作表", "rows": "items", "columns": cols}]}}}}
    report = {"metric_results": {"m": {"items": [
        {"code": "001", "count": 0}, {"code": "002", "count": 40}, {"code": "003", "count": 30}]}}}
    files = {kind: tmp_path / f"report.{ext}" for kind, ext in [("markdown", "md"), ("html", "html"),
                                                               ("docx", "docx"), ("ledger", "xlsx")]}
    files["markdown"].write_text("**表 1-1 分类表**\n\n| 代码 | 计数 |\n| --- | --- |\n| 001 | 0 |\n", encoding="utf-8")
    files["html"].write_text('<meta charset="utf-8"><p><strong>表 1-1 分类表</strong></p>'
                             "<table><tr><th>代码</th><th>计数</th></tr><tr><td>001</td><td>0</td></tr></table>", encoding="utf-8")
    doc = Document()
    table = doc.add_table(rows=3, cols=2)
    caption = OxmlElement("w:tblCaption")
    caption.set(qn("w:val"), "表 1-1 分类表")
    table._tbl.tblPr.append(caption)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "表 1-1 分类表\n展示范围"
    table.cell(1, 0).text, table.cell(1, 1).text = "代码", "计数"
    table.cell(2, 0).text, table.cell(2, 1).text = "001", "0"
    doc.save(files["docx"])
    book = Workbook()
    sheet = book.active
    sheet.title = "分类工作表"
    for values in (["代码", "计数"], ["001", 0], ["002", 40], ["003", 30]):
        sheet.append(values)
    book.save(files["ledger"])
    result = {key: {path.suffix[1:] if key == "markdown" else key: path} for key, path in files.items()}
    result["markdown"] = {"md": files["markdown"]}
    return profile, specs, report, result, block


def test_reads_actual_formatted_body_and_full_raw_workbook_independently(tmp_path: Path):
    profile, spec, report, paths, _ = fixture(tmp_path)
    checks = read_artifacts(prepare_artifacts(profile, spec, report), paths)
    assert [(r["format"], r["status"], r["rows"]) for r in checks] == [
        ("markdown", "verified", 1), ("html", "verified", 1), ("docx", "verified", 1), ("xlsx", "verified", 3)]
    receipt = summarize({}, {}, checks)
    assert recorded_review({"mock": False, "finding_review": receipt}) == receipt
    assert recorded_review({"mock": True, "finding_review": receipt}) is None
    assert "001" not in str(receipt)  # No report cell values in the receipt.

    path = paths["ledger"]["ledger"]
    book = load_workbook(path)
    book["分类工作表"]["A2"] = 1  # Wrong type and lost leading zeros in the actual file.
    book.save(path)
    checks = read_artifacts(prepare_artifacts(profile, spec, report), paths)
    assert checks[-1]["status"] == "mismatch" and "第 1 列" in checks[-1]["reason"]
    assert all(row["status"] == "verified" for row in checks[:-1])


def test_refuses_ambiguous_targets_and_shows_real_body_changes(tmp_path: Path):
    profile, spec, report, paths, block = fixture(tmp_path)
    p = paths["markdown"]["md"]
    same = p.read_text(encoding="utf-8")
    p.write_text(same.replace("| 001 | 0 |", "| 001 | 9 |"), encoding="utf-8")
    assert read_artifacts(prepare_artifacts(profile, spec, report), paths)[0]["status"] == "mismatch"
    p.write_text(same + "\n" + same, encoding="utf-8")
    assert read_artifacts(prepare_artifacts(profile, spec, report), paths)[0]["status"] == "manual"
    block["table_order"] = {"key": "count", "direction": "sideways"}
    result = read_artifacts(prepare_artifacts(profile, spec, report), paths)
    assert len(result) == 1 and result[0]["format"] == "binding" and result[0]["status"] == "manual"
    del block["table_order"]
    block["title"] = "分类表 {total}"
    result = read_artifacts(prepare_artifacts(profile, spec, report), paths)
    assert len(result) == 1 and result[0]["status"] == "manual" and "动态标题" in result[0]["reason"]


def test_readback_baseline_does_not_change_after_a_writer_mutates_source_values(tmp_path: Path):
    profile, spec, report, paths, _ = fixture(tmp_path)
    plan = prepare_artifacts(profile, spec, report)
    report["metric_results"]["m"]["items"][0]["count"] = 77
    assert all(item["status"] == "verified" for item in read_artifacts(plan, paths))



def test_sorted_filtered_snapshot_can_be_covered_by_sheet_in_a_different_order(tmp_path):
    profile, spec, report, _, block = fixture(tmp_path)
    raw = report["metric_results"]["m"]["items"]
    raw[:] = [{"code": "040", "count": 40}, {"code": "030", "count": 30},
              {"code": "020", "count": 20}, {"code": "010", "count": 10}]
    base = {"key": "count", "op": "gte", "value": 20}
    block.update(limit=2, row_filter=base, table_order={"key": "count", "direction": "asc"})
    ledger = profile["render"]["ledgers"]["counts"]["sheets"][0]
    ledger.update(row_filter=base, limit_unbounded=True)
    plan = prepare_artifacts(profile, spec, report)
    assert not plan.checks and len(plan.tables) == 1
    table = plan.tables[0]
    assert table.body_rows == [["020", "20"], ["030", "30"]]
    assert table.sheet_rows == [["040", 40], ["030", 30], ["020", 20]]
    raw[2]["count"] = 999
    assert table.sheet_rows[-1] == ["020", 20]  # Frozen before document rendering.

    raw[2]["count"] = 20
    ledger["row_filter"] = {"key": "count", "op": "gte", "value": 30}
    plan = prepare_artifacts(profile, spec, report)
    assert not plan.tables and plan.checks[0]["status"] == "manual"
    assert "未覆盖正文实际选择的源记录" in plan.checks[0]["reason"]


def test_duplicate_occurrences_and_missing_sort_key_are_not_passed_by_equal_counts(tmp_path):
    profile, spec, report, _, block = fixture(tmp_path)
    row = {"code": "同一内容", "count": 1}
    report["metric_results"]["m"]["items"] = [row, {"code": "其他", "count": 10}, row]
    block.update(limit=2, table_order={"key": "count", "direction": "asc"})
    ledger = profile["render"]["ledgers"]["counts"]["sheets"][0]
    ledger["limit"] = 2
    plan = prepare_artifacts(profile, spec, report)
    assert not plan.tables and "未覆盖正文" in plan.checks[0]["reason"]
    ledger["limit_unbounded"] = True
    assert len(prepare_artifacts(profile, spec, report).tables) == 1
    block["table_order"] = {"key": "not_in_result", "direction": "asc"}
    assert "排序字段" in prepare_artifacts(profile, spec, report).checks[0]["reason"]


def test_exact_long_identifiers_are_supported_as_text_but_not_with_lossy_integer_format(tmp_path):
    profile, spec, report, _, block = fixture(tmp_path)
    exact_id = 123456789012345678
    report["metric_results"]["m"]["items"][0]["count"] = exact_id
    plan = prepare_artifacts(profile, spec, report)
    assert not plan.tables and "精度" in plan.checks[0]["reason"]
    block["columns"][1]["format"] = "text"
    plan = prepare_artifacts(profile, spec, report)
    assert plan.tables[0].body_rows[0][1] == str(exact_id)
    assert plan.tables[0].sheet_rows[0][1] == str(exact_id)


def test_word_continuation_is_manual_without_downgrading_other_outputs(tmp_path):
    profile, spec, report, paths, _ = fixture(tmp_path)
    path = paths["docx"]["docx"]
    doc = Document(path)
    later = doc.add_table(rows=1, cols=2)
    caption = OxmlElement("w:tblCaption")
    caption.set(qn("w:val"), "表 1-1 分类表（续表 2/2）")
    later._tbl.tblPr.append(caption)
    doc.save(path)
    checks = read_artifacts(prepare_artifacts(profile, spec, report), paths)
    assert {row["format"]: row["status"] for row in checks} == {
        "markdown": "verified", "html": "verified", "docx": "manual", "xlsx": "verified"}
    assert "多段续表" in checks[2]["reason"]
