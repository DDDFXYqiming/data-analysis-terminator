from pathlib import Path
from types import SimpleNamespace

import pytest

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from openpyxl import Workbook, load_workbook

from terminator.render.artifact_readback import prepare_artifacts, read_artifacts
from terminator.render.blocks import Table
from terminator.render.docx_style import DocxConfig, build_document, render_blocks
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


def _segment_fixture(tmp_path, *, size=5, one_col=False):
    profile, spec, report, paths, block = fixture(tmp_path)
    if one_col:
        del block["columns"][1:]
        profile["render"]["docx"] = {"numbering": {"table_prefix": "附表"}}
    prefix = "附表" if one_col else "表"
    block["limit"] = 12
    report["metric_results"]["m"]["items"] = [{"code": f"ID{i:02}", "count": i} for i in range(1, 13)]
    plan = prepare_artifacts(profile, spec, report)
    expected = plan.tables[0]
    head, rows = expected.body_head, expected.body_rows
    path = paths["docx"]["docx"]
    cfg = DocxConfig(table_segment_rows=size, repeat_table_context=True)
    doc = build_document(cfg)
    word = Table(caption=f"{prefix} 1-1 分类表", headers=tuple(head), rows=tuple(map(tuple, rows)))
    render_blocks(doc, [word], cfg)
    doc.save(path)
    paths["markdown"]["md"].write_text(
        f"**{prefix} 1-1 分类表**\n\n" + "\n".join("| " + " | ".join(cells) + " |"
            for cells in [head, ["---"] * len(head), *rows]), encoding="utf-8")
    paths["html"]["html"].write_text(
        f'<meta charset="utf-8"><p>{prefix} 1-1 分类表</p><table>' +
        "".join("<tr>" + "".join(f"<td>{value}</td>" for value in cells) + "</tr>" for cells in [head, *rows]) +
        "</table>", encoding="utf-8")
    book = Workbook()
    book.active.title = "分类工作表"
    for values in [expected.sheet_head, *expected.sheet_rows]:
        book.active.append(values)
    book.save(paths["ledger"]["ledger"])
    return plan, paths, path


@pytest.mark.parametrize("one_col", [False, True])
@pytest.mark.parametrize("size", [0, 5])
def test_actual_word_with_repeat_context_is_read_including_one_column(tmp_path, one_col, size):
    plan, paths, _ = _segment_fixture(tmp_path, size=size, one_col=one_col)
    assert [(row["status"], row["rows"]) for row in read_artifacts(plan, paths)] == [("verified", 12)] * 4


@pytest.mark.parametrize(("change", "status", "reason"), [
    ("missing-first", "mismatch", "续表"),
    ("missing-middle", "mismatch", "续表"),
    ("missing-last", "mismatch", "续表"),
    ("out-of-order", "mismatch", "续表"),
    ("duplicate-part", "mismatch", "续表"),
    ("duplicate-title", "manual", "同名表"),
    ("wrong-base", "manual", "同名表"),
    ("not-adjacent", "mismatch", "续表"),
    ("wrong-range", "mismatch", "展示行范围"),
    ("wrong-header", "mismatch", "表头"),
    ("wrong-value", "mismatch", "第 6 个数据行、第 2 列"),
])
def test_bad_word_segments_never_pass_or_downgrade_other_artifacts(tmp_path, change, status, reason):
    from copy import deepcopy

    plan, paths, path = _segment_fixture(tmp_path)
    doc = Document(path)
    a, b, c = doc.tables
    if change.startswith("missing-"):
        table = {"missing-first": a, "missing-middle": b, "missing-last": c}[change]
        table._tbl.getparent().remove(table._tbl)
    elif change == "out-of-order":
        b._tbl.addprevious(c._tbl)
    elif change == "duplicate-part":
        b._tbl.addnext(deepcopy(b._tbl))
    elif change == "duplicate-title":
        c._tbl.addnext(deepcopy(a._tbl))
    elif change == "wrong-base":
        b._tbl.tblPr.find(qn("w:tblCaption")).set(qn("w:val"), "表 1-2 分类表（续表 2/3）")
    elif change == "not-adjacent":
        b._tbl.addprevious(doc.add_table(rows=1, cols=1)._tbl)
    elif change == "wrong-range":
        b.cell(0, 0).text = b.cell(0, 0).text.replace("第 6 至 10", "第 7 至 10")
    elif change == "wrong-header":
        b.cell(1, 0).text = "不是代码"
    elif change == "wrong-value":
        b.cell(2, 1).text = "9988"
    doc.save(path)
    checks = read_artifacts(plan, paths)
    assert {row["format"]: row["status"] for row in checks} == {
        "markdown": "verified", "html": "verified", "docx": status, "xlsx": "verified"}
    assert reason in checks[2]["reason"]
    assert "9988" not in str(checks)



def _grouped_fixture(tmp_path, *, segment_rows=5, repeat=True):
    from terminator.render.md_to_html import _md_to_html
    from terminator.render.table_section import _table

    profile, spec, report, paths, block = fixture(tmp_path)
    cols = [{"key": "code", "label": "代码"},
            {"key": "count", "label": "计数", "format": "int", "header_group": "证据"},
            {"key": "other", "label": "另一列", "header_group": "证据"},
            {"key": "month", "label": "月别"},
            {"key": "flag", "label": "复核", "header_group": "证据"}]
    block.update(columns=cols, limit=12, repeat_headers=repeat)
    ledger = profile["render"]["ledgers"]["counts"]["sheets"][0]
    ledger["columns"] = [{key: val for key, val in col.items() if key != "header_group"} for col in cols]
    rows = [{"code": f"ID{i:02}", "count": i, "other": "有", "month": "甲", "flag": "乙"} for i in range(1, 14)]
    data = report["metric_results"]["m"] = {"items": rows}
    for fmt in ("markdown", "html", "docx"):
        source = "\n".join(_table(data, block, target=fmt))
        if fmt == "markdown":
            paths[fmt]["md"].write_text(source, encoding="utf-8")
        elif fmt == "html":
            paths[fmt][fmt].write_text('<meta charset="utf-8">' + _md_to_html(source), encoding="utf-8")
        else:
            from terminator.render.blocks import markdown_to_blocks

            cfg = DocxConfig(table_segment_rows=segment_rows, repeat_table_context=True)
            doc = build_document(cfg)
            render_blocks(doc, markdown_to_blocks(source), cfg)
            doc.save(paths[fmt][fmt])
    book = Workbook()
    sheet = book.active
    sheet.title = "分类工作表"
    sheet.append([col["label"] for col in cols])
    for row in rows:
        sheet.append([row[col["key"]] for col in cols])
    book.save(paths["ledger"]["ledger"])
    return profile, spec, report, paths, block


@pytest.mark.parametrize("repeat", [False, True])
def test_grouped_body_is_checked_in_each_format_and_preserves_single_or_segmented_word(tmp_path, repeat):
    profile, spec, report, paths, _ = _grouped_fixture(tmp_path, repeat=repeat)
    assert len(Document(paths["docx"]["docx"]).tables) == (3 if repeat else 1)
    plan = prepare_artifacts(profile, spec, report)
    assert [(x["format"], x["status"], x["rows"]) for x in read_artifacts(plan, paths)] == [
        ("markdown", "verified", 12), ("html", "verified", 12), ("docx", "verified", 12), ("xlsx", "verified", 13)]


@pytest.mark.parametrize(("fmt", "change"), [
    ("html", "colspan"), ("html", "rowspan"), ("html", "label"), ("html", "body"),
    ("docx", "gridSpan"), ("docx", "vMerge"), ("docx", "second-band-repeat"),
    ("markdown", "label"),
])
def test_checked_groups_reject_actual_header_or_span_changes_independently(tmp_path, fmt, change):
    from lxml import html

    profile, spec, report, paths, _ = _grouped_fixture(tmp_path)
    plan = prepare_artifacts(profile, spec, report)
    path = next(iter(paths[fmt].values()))
    if fmt == "html":
        root = html.fromstring(path.read_bytes())
        if change == "colspan":
            root.xpath("//thead/tr[1]/th[@scope='colgroup']")[0].set("colspan", "1")
        elif change == "rowspan":
            root.xpath("//thead/tr[1]/th[@scope='col']")[0].set("rowspan", "1")
        elif change == "body":
            root.xpath("//tbody/tr[1]/td")[0].set("rowspan", "2")
        else:
            root.xpath("//thead/tr[2]/th")[0].text = "误标签99000"
        path.write_bytes(html.tostring(root, encoding="utf-8"))
    elif fmt == "docx":
        doc = Document(path)
        t = doc.tables[1]
        if change == "gridSpan":
            t.rows[1]._tr.tc_lst[1].grid_span = 1
        elif change == "vMerge":
            t.rows[2]._tr.tc_lst[0].vMerge = "restart"
        else:
            el = t.rows[2]._tr.xpath("./w:trPr/w:tblHeader")[0]
            el.set(qn("w:val"), "false")
        doc.save(path)
    else:
        path.write_text(path.read_text().replace("证据 / 计数", "误标签99000 / 计数"), encoding="utf-8")
    checks = {row["format"]: row for row in read_artifacts(plan, paths)}
    assert checks[fmt]["status"] == "mismatch", checks
    assert all(row["status"] == "verified" for key, row in checks.items() if key != fmt)
    assert "99000" not in str(checks)


@pytest.mark.parametrize("unsupported", ["header_hidden", "merge"])
def test_grouped_header_does_not_extend_audit_to_hidden_or_merged_data(tmp_path, unsupported):
    profile, spec, report, paths, block = _grouped_fixture(tmp_path)
    block["columns"][1][unsupported] = True
    checks = read_artifacts(prepare_artifacts(profile,spec,report),paths)
    assert [(x["format"],x["status"]) for x in checks] == [("binding", "manual")]


def test_frozen_header_groups_are_not_recomputed_from_mutable_configuration(tmp_path):
    profile, spec, report, paths, block = _grouped_fixture(tmp_path)
    plan = prepare_artifacts(profile, spec, report)
    block["columns"][2]["header_group"] = "后来改列"
    assert all(x["status"] == "verified" for x in read_artifacts(plan, paths))
    checks = read_artifacts(prepare_artifacts(profile, spec, report), paths)
    assert [(x["format"], x["status"]) for x in checks] == [
        ("markdown", "mismatch"), ("html", "mismatch"), ("docx", "mismatch"), ("xlsx", "verified")]
