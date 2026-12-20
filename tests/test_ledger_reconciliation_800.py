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
