from copy import deepcopy

from openpyxl import load_workbook

from terminator.render.table_section import _table, display_table
from terminator.render.xlsx_ledger import render_ledger


def test_table_selection_preserves_sources_stable_ties_totals_and_independent_caps():
    data = {"items": [{"shop": shop, "value": v} for shop, v in zip("ABCDE", [2, "11", 2, None, 0])]}
    before = deepcopy(data)
    block = dict(type="table", columns=[dict(key="shop"), dict(key="value", label="金额")],
                 limit=2, table_order=dict(key="value", direction="desc"))
    _, _, rows, _, note = display_table(data, block)
    assert [r["shop"] for r in rows] == ["B", "A"]
    assert note == "共 5 条，按金额降序展示前 2 条。"
    assert note in _table(data, block)
    assert note not in _table(data, dict(block, show_limit_note=False))
    unlimited = dict(block, limit_unbounded=True, table_order=dict(key="value", direction="asc"))
    assert [r["shop"] for r in display_table(data, unlimited)[2]] == list("EACBD")
    assert display_table(data, unlimited)[4] == ""
    filtered = dict(block, row_filter={"key": "value", "op": "lte", "value": 2})
    assert [r["shop"] for r in display_table(data, filtered)[2]] == ["A", "C"]
    assert display_table(data, filtered)[4].startswith("共 3 条")
    assert data == before
    pivot = dict(data, pivotSeries=True, items=data["items"] + [dict(pivot_kind="汇总", value=15)])
    assert [r["value"] for r in display_table(pivot, block)[2]] == ["11", 2, 15]
    assert display_table(pivot, block)[4] == note
    large = dict(items=[dict(value=i) for i in range(501)])
    assert len(display_table(large, {})[2]) == 200
    assert len(display_table(large, unlimited)[2]) == 501


def test_routed_table_appends_without_overwriting_or_changing_other_sheets(tmp_path):
    data = {"metric_results": {"sales": {"items": [{"value": i} for i in range(501)]}}}
    block = dict(type="table", ledger_only=True, ledger_sheet="销售", metric="sales",
                 ledger_append=True, columns=[dict(key="value", label="金额")], limit_unbounded=True)
    sheets = [dict(sheet_name=name, columns=[dict(key="value")], limit=1) for name in ("销售", "其他")]
    cfg = dict(ledgers={"book": dict(metric="sales", sheets=sheets)},
               content_templates={"sections": {"sec": {"blocks": [dict(type="row", blocks=[block])]}}})
    path = tmp_path / "actual.xlsx"
    render_ledger(data, cfg, path)
    workbook = load_workbook(path)
    assert workbook.sheetnames == ["销售", "其他"]
    assert list(workbook["销售"].values) == [("value",), (0,), (None,), ("金额",)] + [(i,) for i in range(501)]
    assert list(workbook["其他"].values) == [("value",), (0,)]
    block["ledger_append"] = False
    render_ledger(data, cfg, path)
    assert list(load_workbook(path)["销售"].values) == [("value",), (0,)]
