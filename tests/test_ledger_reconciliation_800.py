from copy import deepcopy

import pytest
from openpyxl import load_workbook

from terminator.config.profile import metric_requirements_from_profile
from terminator.render.ledger_reconciliation import definitions_of, plan_rules
from terminator.render.xlsx_ledger import render_ledger


def fixture():
    sheet = {"sheet_name": "店 O'Brien", "rows": "items", "limit": 25, "page_rows": 1,
             "columns": [{"key": "site", "label": "同名"}, {"key": "volume", "label": "同名"}],
             "reconciliation": [
                 {"label": "=1+1", "actual": {"kind": "sum", "column": "volume"},
                  "control": {"kind": "fixed", "value": 4}, "tolerance": 0.1},
                 {"label": "记录行", "actual": {"kind": "rows"},
                  "control": {"kind": "metric", "metric": "independent"}},
             ]}
    render = {"ledger_directory": True, "ledgers": {"detail": {"metric": "groups", "sheets": [sheet]}}}
    profile = {"report": {}, "render": render, "metrics": {"metrics": [
        {"id": "groups", "module": "aggregate"}, {"id": "independent", "module": "count_total"},
        {"id": "not_selected", "module": "count_total"},
    ]}}
    report = {"metric_results": {"groups": {"complete": True, "approximate": False, "items": [
        {"site": "=1+1", "volume": 2}, {"site": "北", "volume": 2},
    ]}, "independent": {"total": 4}}}
    return sheet, render, profile, report


def test_actual_addresses_stable_after_column_move_and_sheet_rename(tmp_path):
    sheet, render, profile, report = fixture()
    assert metric_requirements_from_profile(profile).ledger == ("groups", "independent")
    path = tmp_path / "actual.xlsx"
    render_ledger(report, render, path, full_profile=profile)
    with path.open("rb") as f:
        book = load_workbook(f)
    original = "店 O'Brien"
    assert book.sheetnames == ["目录", original, original + " (续2)", "数字勾稽"]
    assert book[original]["A2"].data_type == "s" and book[original]["A2"].value == "=1+1"
    assert book[original]["B2"].value == 2
    check = book["数字勾稽"]
    assert check["A2"].data_type == "s" and check["A2"].value == "=1+1"
    assert check["B2"].value == 4 and check["B2"].data_type == "n"
    assert check["C2"].value == "=SUM('店 O''Brien'!$B$2:$B$2,'店 O''Brien (续2)'!$B$2:$B$2)"
    assert check["C3"].value == "=SUM(ROWS('店 O''Brien'!$A$2:$A$2),ROWS('店 O''Brien (续2)'!$A$2:$A$2))"
    assert check["D2"].value == "=C2-B2"
    assert "容差（含边界）：0.1" in check["A2"].comment.text
    assert book["目录"]["A4"].hyperlink.location.endswith("!A1")
    assert not book._external_links and book.calculation.fullCalcOnLoad is True
    book.close()

    sheet["columns"].reverse()
    sheet["sheet_name"] = "重命名位置"
    report["metric_results"]["groups"]["items"].append({"site": "东", "volume": 1})
    report["metric_results"]["independent"]["total"] = 5
    render_ledger(report, render, path, full_profile=profile)
    book = load_workbook(path)
    assert book["重命名位置"]["A2"].value == 2
    assert book["数字勾稽"]["C2"].value == "=SUM('重命名位置'!$A$2:$A$2,'重命名位置 (续2)'!$A$2:$A$2,'重命名位置 (续3)'!$A$2:$A$2)"
    assert book["数字勾稽"]["B3"].value == 5
    book.close()


@pytest.mark.parametrize("condition", ["unknown", "partial", "truncated", "nonnumeric", "empty", "no_control"])
def test_truthful_unknown_empty_and_incomplete(tmp_path, condition):
    sheet, render, profile, report = fixture()
    data = report["metric_results"]["groups"]
    if condition == "unknown":
        data.pop("complete")
    elif condition == "partial":
        data["rowset_coverage"] = {"items": "limited"}
    elif condition == "truncated":
        sheet["limit"] = 1
    elif condition == "nonnumeric":
        data["items"][0]["volume"] = ""
    elif condition == "empty":
        data["items"] = []
    else:
        report["metric_results"].pop("independent")
    out = tmp_path / "check.xlsx"
    render_ledger(report, render, out, full_profile=profile)
    book = load_workbook(out)
    check = book["数字勾稽"]
    if condition not in ("empty", "no_control"):
        assert check["C2"].value is None and check["D2"].value is None and "未" in check["A2"].comment.text
    elif condition == "empty":
        assert check["C2"].value == "=SUM(0)" and check["D2"].value == "=C2-B2"
        assert "完整范围为空" in check["A2"].comment.text
    else:
        assert check["C3"].data_type == "f" and check["B3"].value is None and check["D3"].value is None
        assert "未取得独立控制值" in check["A3"].comment.text
    book.close()


def test_validation_uses_bindings_not_text_or_formula(tmp_path):
    sheet, render, profile, report = fixture()
    definitions = definitions_of(profile)
    with pytest.raises(ValueError, match="没有正文追加"):
        plan_rules(render, definitions, {"店 o'brien"})
    copy = deepcopy(render)
    duplicate = deepcopy(sheet)
    duplicate.pop("reconciliation")
    copy["ledgers"]["detail"]["sheets"].append(duplicate)
    with pytest.raises(ValueError, match="工作表"):
        plan_rules(copy, definitions)
    sheet["reconciliation"][0]["actual"]["formula"] = "=WEBSERVICE(...)"
    with pytest.raises(ValueError, match="格式无效"):
        plan_rules(render, definitions)
    del sheet["reconciliation"][0]["actual"]["formula"]
    sheet["reconciliation"][0]["actual"]["column"] = "former_key"
    with pytest.raises(ValueError, match="列丢失"):
        plan_rules(render, definitions)
    sheet["reconciliation"][0]["actual"]["column"] = "volume"
    definitions["groups"]["inputs"] = {"source": "independent"}
    with pytest.raises(ValueError, match="独立总量"):
        plan_rules(render, definitions)
    sheet.pop("reconciliation")
    path = tmp_path / "legacy.xlsx"
    render_ledger(report, render, path)
    book = load_workbook(path)
    assert len(book.sheetnames) == 3 and "数字勾稽" not in book.sheetnames
    book.close()


def test_multisheet_checks_follow_actual_keys_and_business_directory_order(tmp_path):
    from terminator.render.ledger_reconciliation import bound_sheet_ids

    sheet, render, profile, report = fixture()
    sheet["sheet_name"] = "区域表"
    sheet["columns"] = [{"key":"volume", "label":"同名"}, {"key":"site", "label":"同名"}]
    sheet["business_directory"] = {"group":"业务", "order":2, "note":"按正式明细统计"}
    sheet["reconciliation"][0]["actual"] = {
        "kind":"combine", "terms":[
            {"kind":"sum", "column":"volume", "where":[{"column":"site","value":"北*"}]},
            {"kind":"sum", "column":"other", "table":"upstream_a", "sign":"subtract"},
        ],
    }
    render["ledger_business_directory"] = True
    report["metric_results"]["groups"]["items"][0]["site"] = "北*"
    render["ledgers"]["sup"] = {"metric":"other_metric", "sheets":[
        {"sheet_name":"不同列的中间表", "rows":"rows", "strict_row_source":True,
         "columns":[{"key":"other","label":"同名"}], "reconciliation_id":"upstream_a",
         "business_directory":{"hidden":True}},
    ]}
    render["ledgers"]["early"] = {"metric":"groups", "sheets":[
        {"sheet_name":"先看的表", "rows":"items", "columns":sheet["columns"],
         "business_directory":{"group":"先看", "order":1}},
    ]}
    report["metric_results"]["other_metric"] = {"rows":[{"other":2}], "complete":True}
    assert bound_sheet_ids(render["ledgers"]) == {"upstream_a"}
    workbook = tmp_path / "round.xlsx"
    render_ledger(report, render, workbook, full_profile=profile)
    with workbook.open("rb") as f:
        book = load_workbook(f)
    assert book.sheetnames[:5] == ["业务目录","目录","区域表","区域表 (续2)","不同列的中间表"]
    assert book["不同列的中间表"].sheet_state=="hidden"
    assert book["业务目录"]["A2"].value=="先看 · 先看的表"
    assert book["业务目录"]["A3"].hyperlink.location=="'区域表'!A1"
    assert "按正式明细统计" in book["业务目录"]["C3"].value
    check = book["数字勾稽"]
    assert check["F2"].value=="=北~*" and check["F2"].data_type=="s"
    assert check["C2"].value == (
        "=SUM(SUMIFS('区域表'!$A$2:$A$2,'区域表'!$B$2:$B$2,$F$2),"
        "SUMIFS('区域表 (续2)'!$A$2:$A$2,'区域表 (续2)'!$B$2:$B$2,$F$2))"
        "-SUM('不同列的中间表'!$A$2:$A$2)"
    )
    assert check["D2"].value=="=C2-B2"
    book.close()

    report["metric_results"]["other_metric"]["rowset_coverage"]={"rows":"unavailable"}
    render_ledger(report, render, workbook, full_profile=profile)
    book=load_workbook(workbook)
    assert book["数字勾稽"]["B2"].value==4
    assert book["数字勾稽"]["C2"].value is None and book["数字勾稽"]["D2"].value is None
    book.close()


def test_removed_cross_sheet_identity_is_not_guessed():
    sheet, render, profile, _ = fixture()
    sheet["reconciliation"][0]["actual"] = {"kind":"combine","terms":[{"kind":"rows","table":"old_sheet"}]}
    with pytest.raises(ValueError,match="所选工作表已移除"):
        plan_rules(render,definitions_of(profile))


def test_declared_scalar_authority_saves_only_complete_independent_control(tmp_path):
    sheet, render, profile, report = fixture()
    control = {"kind":"metric","metric":"authority","field":"values.confirmed"}
    sheet["reconciliation"][0]["control"] = control
    profile["metrics"]["metrics"].append({"id":"authority","module":"aggregate","dimensions":[],
        "measures":[{"key":"confirmed","op":"count"}]})
    report["metric_results"]["authority"] = {"values":{"confirmed":4},"complete":True,"approximate":False}
    assert metric_requirements_from_profile(profile).ledger == ("groups","authority","independent")
    out=tmp_path/"scalar.xlsx"
    render_ledger(report,render,out,full_profile=profile)
    book=load_workbook(out)
    assert book["数字勾稽"]["B2"].value==4 and book["数字勾稽"]["D2"].value=="=C2-B2"
    book.close()
    report["metric_results"]["authority"]["complete"]=None
    render_ledger(report,render,out,full_profile=profile)
    book=load_workbook(out)
    assert book["数字勾稽"]["B2"].value is None and book["数字勾稽"]["D2"].value is None
    book.close()
    control["field"]="values.unpublished"
    with pytest.raises(ValueError,match="公开标量"):
        plan_rules(render,definitions_of(profile))
    control["field"]="values.confirmed"
    profile["metrics"]["metrics"][-1]["inputs"]={"actual":"groups"}
    with pytest.raises(ValueError,match="独立总量"):
        plan_rules(render,definitions_of(profile))


@pytest.mark.parametrize("match_rows,expected", [
    ([{"period":"2026-03","region":"south","people":9},{"period":"2026-02","region":"north","people":0}], True),
    ([{"period":"2026-03","region":"south","people":9}], False),
    ([{"period":"2026-02","region":"north","people":0},{"period":"2026-02","region":"north","people":2}], False),
    ([{"period":"2026-02","region":"north","people":None}], False),
])
def test_cell_controls_use_written_unique_authority_not_position(tmp_path, match_rows, expected):
    from terminator.render.ledger_reconciliation import bound_sheet_ids

    sheet, render, profile, report = fixture()
    sheet["reconciliation"][0]["control"] = {"kind":"cell","table":"control_v1","column":"people",
                                                "keys":{"period":"2026-02","region":"north"}}
    render["ledgers"]["personnel"] = {"metric":"staff", "sheets":[{"sheet_name":"独立控制", "rows":"rows",
        "reconciliation_id":"control_v1", "page_rows":1, "limit_unbounded":True,
        "worksheet_intro":{"title":"=not-a-formula","notes":["标题之后","公示口径"]},
        "columns":[{"key":"people","label":"人数"},{"key":"period","label":"账期"},{"key":"region","label":"地区"}]}]}
    profile["metrics"]["metrics"].append({"id":"staff","module":"auxiliary_evidence","evidence_mode":"personnel",
                                            "evidence_source":"ev_"+"0"*32,"evidence_version":1})
    assert "control_v1" in bound_sheet_ids(render["ledgers"])
    report["metric_results"]["staff"] = {"rows":match_rows,"rowset_coverage":{"rows":"complete"}}
    render["ledger_business_directory"] = True
    out=tmp_path/"controls.xlsx"
    render_ledger(report,render,out,full_profile=profile)
    book=load_workbook(out)
    check=book["数字勾稽"]
    assert bool(check["B2"].value) is expected
    assert bool(check["D2"].value) is expected
    control=book["独立控制"]
    assert control["A1"].value == "=not-a-formula" and control["A1"].data_type == "s"
    assert control["A4"].value=="人数" and control.freeze_panes=="A5" and control.auto_filter.ref=="A4:C5"
    assert any(cell.hyperlink and cell.hyperlink.location=="'独立控制'!A4" for cell in book["业务目录"]["A"])
    if expected:
        assert book["独立控制 (续2)"]["A5"].value == 0
        assert check["B2"].value=='=IF(ISNUMBER(\'独立控制 (续2)\'!$A$5),\'独立控制 (续2)\'!$A$5,"")'
        assert check["D2"].value=='=IF(AND(ISNUMBER(B2),ISNUMBER(C2)),C2-B2,"")'
        from terminator.render.artifact_readback import _xlsx
        assert _xlsx(out,"独立控制",2,1,("=not-a-formula","标题之后","公示口径")) == [
            ["人数","账期","地区"],[9,"2026-03","south"],[0,"2026-02","north"]]
    book.close()
    profile["metrics"]["metrics"][0]["inputs"]={"authority":"staff"}
    with pytest.raises(ValueError,match="独立授权"):
        plan_rules(render,definitions_of(profile))
