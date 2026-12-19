from types import SimpleNamespace

from openpyxl import load_workbook
from openpyxl.utils.cell import range_to_tuple
import pytest

from terminator.render.artifact_readback import prepare_artifacts
from terminator.render.ledger_directory import SheetAudit
from terminator.render.ledger_grouping import MAX_LEDGER_GROUPS, group_titles, grouping_key, split_groups
from terminator.render.xlsx_ledger import preview_sheet, render_ledger

COLS = [{"key": "id", "label": "编号"}, {"key": "kind", "label": "类别"}, {"key": "n", "label": "量"}]
DATA = [
    {"id": "007", "kind": "A/B", "n": 50},
    {"id": "002", "kind": "北区", "n": 40},
    {"id": "003", "kind": "A?B", "n": 60},
    {"id": "004", "kind": "北区", "n": 10},
    {"id": "011", "kind": "北区", "n": 20},
    {"id": "012", "kind": None, "n": 10},
    {"id": "013", "kind": "空值", "n": 25},
    {"id": "014", "n": 35},
    {"id": "015", "kind": "", "n": 5},
    {"id": "016", "kind": "筛掉", "n": 1},
    {"id": "017", "kind": "前N以外", "n": 30},
]


def setup():
    block = dict(rows="items", sheet_name="分区", group_by="kind", columns=COLS, page_rows=2, limit=9,
                 row_filter=dict(key="n", op="gte", value=5))
    reserved = dict(rows="items", sheet_name="分区 · A_B", limit=1, columns=COLS)
    return block, dict(ledger_directory=True, ledgers={"work": {"metric": "m", "sheets": [block, reserved]}})


def test_write_selected_rows_owned_by_one_logical_sheet_even_with_physical_pages(tmp_path):
    block, render = setup()
    report = dict(metric_results={"m": {"items": DATA}})
    path = tmp_path / "primary.xlsx"
    render_ledger(report, render, path)
    book = load_workbook(path)
    expected = {
        "分区 · A_B (2)": ["007"], "分区 · A_B (3)": ["003"], "分区 · 北区": ["002", "004"],
        "分区 · 北区 (续2)": ["011"], "分区 · 空值": ["013"], "分区 · 空值 (2)": ["012", "015"],
        "分区 · 缺少字段": ["014"], "分区 · A_B": ["007"],
    }
    assert book.sheetnames == ["目录", *expected]
    for expected_name, entry in zip(expected, book["目录"].iter_rows(min_row=2), strict=True):
        link = entry[0].hyperlink
        assert link.target is None
        title, (col, row, _, _) = range_to_tuple(link.location)
        assert (title, col, row) == (expected_name, 1, 1)
        actual = list(book[title].values)
        assert actual[0] == ("编号", "类别", "量")
        assert [r[0] for r in actual[1:]] == expected[title]
        assert entry[6].value == len(expected[title])
        if title == "分区 · 空值":
            assert "文本「空值」" in entry[-1].value
        if title == "分区 · 缺少字段":
            assert "缺少字段" in entry[-1].value
    assert [row[0] for row in list(book["分区 · 北区"].values)[1:] + list(book["分区 · 北区 (续2)"].values)[1:]] == ["002","004","011"]
    assert sum(len(ids) for name, ids in expected.items() if name != "分区 · A_B") == 9
    audit = SheetAudit("分区", "m")
    assert len(preview_sheet(report["metric_results"]["m"], block, audit)[1]) == 9
    assert any("拆为 6 张逻辑表（含续表共 7 张）" in line for line in audit.notes)
    assert any("9/10 行" in line for line in audit.notes)


def test_append_new_category_and_explicit_binding_receipt(tmp_path):
    block, render = setup()
    block["limit_unbounded"] = True
    report = dict(metric_results={"m": {"items": DATA + [{"id": "021", "kind": "新区", "n": 55}]}})
    lookup = {"type": "table", "title": "正文表", "metric": "m", "rows": "items", "columns": COLS,
              "verify_with_ledger": "分区", "limit": 1}
    render["content_templates"] = {"sections": {"s": {"blocks": [lookup]}}}
    spec = SimpleNamespace(chapters=[SimpleNamespace(id="c",sections=[SimpleNamespace(id="s", title="节",renderer="table_section")])],
                           markdown_outputs=[],html_outputs=[],docx_outputs=[])
    plan = prepare_artifacts({"render":render}, spec, report)
    assert not plan.tables
    assert [(r["format"],r["status"]) for r in plan.checks] == [("binding","manual")]
    assert "拆成多张逻辑表" in plan.checks[0]["reason"] and "另绑定" in plan.checks[0]["reason"]
    path = tmp_path / "append.xlsx"
    render_ledger(report, render, path)
    book = load_workbook(path, read_only=True)
    assert list(book["分区 · 新区"].values)[1] == ("021","新区",55)


def test_no_match_does_not_fabricate_a_group_or_follow_old_route(tmp_path):
    block, render = setup()
    render["ledgers"]["work"]["sheets"] = [block]
    block["row_filter"]["value"] = 100
    path = tmp_path / "empty.xlsx"
    data = dict(metric_results={"m":{"items":DATA}})
    render_ledger(data, render, path)
    book = load_workbook(path)
    assert book.sheetnames == ["目录"] and book.active["A2"].hyperlink is None
    assert "未生成逻辑表" in book.active["J2"].value
    assert render_ledger(data, {**render,"ledger_directory":False}, tmp_path / "none.xlsx") is None

    route = dict(type="table", ledger_only=True, ledger_sheet="分区", ledger_append=True, metric="m", rows="items", columns=COLS)
    render["content_templates"] = {"sections":{"s":{"blocks":[route]}}}
    with pytest.raises(ValueError, match="解除旧路由"):
        render_ledger(data, render, tmp_path / "route.xlsx")


def test_rejects_unselected_column_wrong_shape_and_group_limit():
    block, render = setup()
    assert grouping_key(block) == "kind"
    for patch in ({"group_by":"not_selected"},{"group_by":True},{"nested":"items"},{"table_display":True}):
        with pytest.raises(ValueError,match="拆"):
            grouping_key({**block,**patch})
    with pytest.raises(ValueError,match="没有这个拆表字段"):
        split_groups([{"n":1}], "kind")
    with pytest.raises(ValueError,match="非标量"):
        split_groups([{"kind":["North"]}], "kind")
    with pytest.raises(ValueError,match="没有部分导出"):
        split_groups([{"kind":n} for n in range(MAX_LEDGER_GROUPS + 1)], "kind")
    groups=split_groups([{"kind":False},{"kind":0},{"kind":"0"},{"kind":0.0}], "kind")
    assert [(g.value_type,len(g.rows)) for g in groups] == [("布尔",1),("数值",2),("文本",1)]
    titles=group_titles("业"*38,split_groups([{"kind": "'🚚*班" * 8}, {"kind": "🚚?班" * 9}],"kind"),set())
    assert len(set(titles)) == 2 and all(len(x.encode("utf-16-le"))//2<=31 and "*" not in x and "?" not in x for x in titles)


def test_continuation_respects_utf16_boundary_and_a_reserved_business_sheet(tmp_path):
    from terminator.render.ledger_pages import excel_title_prefix

    block, render = setup()
    block.update(row_filter={"key":"n","op":"gte","value":1}, page_rows=1)
    source = [{"id":"001","kind":"🚚类"*9,"n":1}, {"id":"002","kind":"🚚类"*9,"n":2}]
    group_name = group_titles("分区", split_groups(source,"kind"), set())[0]
    colliding_name = excel_title_prefix(group_name, 26) + " (续2)"
    render["ledgers"]["work"]["sheets"][1]["sheet_name"] = colliding_name
    path = tmp_path / "utf16.xlsx"
    render_ledger({"metric_results":{"m":{"items":source}}},render,path)
    book = load_workbook(path)
    actual_continuation = excel_title_prefix(group_name,26) + " (续3)"
    assert book.sheetnames == ["目录",group_name,actual_continuation,colliding_name]
    assert all(len(name.encode("utf-16-le"))//2 <= 31 for name in book.sheetnames)
    assert book[actual_continuation]["A2"].value == "002" and book[colliding_name]["A2"].value == "001"
