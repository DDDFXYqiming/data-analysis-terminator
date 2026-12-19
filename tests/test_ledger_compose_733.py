from copy import deepcopy

from openpyxl import load_workbook
import pytest

from terminator.config.profile import report_spec_from_profile
from terminator.render.artifact_readback import prepare_artifacts
from terminator.render.ledger_compose import plan_composition, validate_compositions, workbook_sources
from terminator.render.xlsx_ledger import render_ledger

from tests.test_ledger_transfer_733 import fixture_parts as baseline, NAME as bound_sheet

FIRST = "O'Brien 北表"
SECOND = "南表"
EMPTY = "合法空表"
OUTPUT = "贯通合并"
FIELDS = [{"key": "code", "label": "编号"}, {"key": "count", "label": "件数"}]


def fixture_parts(duplicates="exact"):
    cfg = baseline()
    cfg["report"]["title"] = "跨来源台账合并验收"
    cfg["metrics"]["metrics"].append({**deepcopy(cfg["metrics"]["metrics"][0]), "id": "q", "title": "外区清单"})
    cfg["render"]["ledgers"] = {
        "north": {"metric": "m", "sheets": [
            {"sheet_name": FIRST, "rows": "items", "columns": deepcopy(FIELDS),
             "row_filter": {"key": "code", "op": "contains", "value": "000"}, "limit": 3, "page_rows": 2},
        ]},
        "south": {"metric": "q", "sheets": [
            {"sheet_name": SECOND, "rows": "items", "columns": list(reversed(deepcopy(FIELDS))), "limit": 5},
            {"sheet_name": EMPTY, "rows": "items", "columns": deepcopy(FIELDS),
             "row_filter": {"key": "code", "op": "contains", "value": "无命中"}},
        ]},
        "check": {"metric": "m", "sheets": [
            {"sheet_name": bound_sheet, "rows": "items", "columns": deepcopy(FIELDS), "limit": 7},
        ]},
        "merge": {"metric": "m", "sheets": [
            {"sheet_name": OUTPUT, "rows": "__composed__", "columns": deepcopy(FIELDS), "page_rows": 2,
             "compose": {"sources": [FIRST, SECOND, EMPTY], "duplicates": duplicates}},
        ]},
    }
    cfg["render"]["content_templates"]["sections"]["original"]["blocks"] = []
    body = cfg["render"]["content_templates"]["sections"]["s"]["blocks"][0]
    body.update({"columns": deepcopy(FIELDS), "row_filter": {"key": "code", "op": "contains", "value": "0002"}})
    return cfg


REPORT = {"metric_results": {"m": {"items": [
    {"code": "0001", "count": 1}, {"code": "0002", "count": 2},
    {"code": "bad", "count": 500}, {"code": "0001", "count": 1}, {"code": "0004", "count": "2"},
]}, "q": {"items": [
    {"code": "0001", "count": True}, {"code": "0001", "count": 1},
    {"code": "0002", "count": "2"}, {"code": "0003", "count": 3},
]}}}


def test_workbook_aligns_fields_preserves_excel_types_and_writes_real_provenance(tmp_path):
    exact = fixture_parts()
    keep = fixture_parts("keep")
    for cfg, expected in ((exact, 5), (keep, 7)):
        path = tmp_path / ("compose-" + cfg["render"]["ledgers"]["merge"]["sheets"][0]["compose"]["duplicates"] + ".xlsx")
        render_ledger(REPORT, cfg["render"], path, full_profile=cfg)
        book = load_workbook(path)
        pages = [sheet for sheet in book if sheet.title == OUTPUT or sheet.title.startswith(OUTPUT + " (续")]
        assert sum(page.max_row - 1 for page in pages) == expected
        assert all(tuple(c.value for c in page[1]) == ("编号", "件数", "来源工作表", "来源记录数") for page in pages)
        rows = [row for page in pages for row in list(page.rows)[1:]]
        assert all(row[0].data_type == "s" for row in rows)
        assert [row[1].data_type for row in rows if row[0].value == "0001"] == (
            ["n", "b"] if expected == 5 else ["n", "n", "b", "n"]
        )
        assert {row[1].data_type for row in rows if row[0].value == "0002"} == {"n", "s"}
        assert all(row[0].value not in ("bad", "0004") for row in rows)
        assert rows[0][2].value == ("O'Brien 北表、南表" if expected == 5 else FIRST)
        assert rows[0][3].value == (3 if expected == 5 else 1)
        directory = book["目录"]
        hit = [row for row in list(directory.rows)[1:] if row[0].hyperlink.location.startswith("'" + OUTPUT)]
        assert len(hit) == len(pages) and hit[0][7].value == 7
        assert "合法空表：来源结果合法为空" in hit[0][9].value
        for page, row in zip(pages, hit, strict=True):
            assert row[0].hyperlink.location == f"'{page.title}'!A1" and row[6].value == page.max_row - 1
        book.close()


def test_composition_constraints_are_explicit_and_do_not_fabricate_binding(tmp_path):
    cfg = fixture_parts()
    ledgers = cfg["render"]["ledgers"]
    target = ledgers["merge"]["sheets"][0]
    with pytest.raises(ValueError, match="正文追加段"):
        plan_composition(target, workbook_sources(ledgers), {FIRST.casefold()})
    south = ledgers["south"]["sheets"][0]
    south["group_by"] = "code"
    with pytest.raises(ValueError, match="不是普通"):
        validate_compositions(ledgers, set())
    south.pop("group_by")
    south["columns"][0]["unit"] = "小时"
    ledgers["north"]["sheets"][0]["columns"][1]["unit"] = "件"
    with pytest.raises(ValueError, match="单位"):
        validate_compositions(ledgers, set())
    south["columns"][0].pop("unit")
    removed = south["columns"].pop()
    with pytest.raises(ValueError, match="缺少共同字段"):
        validate_compositions(ledgers, set())
    south["columns"].append(removed)
    south["rows"] = "missing"
    with pytest.raises(ValueError, match="找不到指定行集"):
        render_ledger(REPORT, cfg["render"], tmp_path / "missing.xlsx", full_profile=cfg)
    assert not (tmp_path / "missing.xlsx").exists()
    south["rows"] = "items"

    body = cfg["render"]["content_templates"]["sections"]["s"]["blocks"][0]
    body["verify_with_ledger"] = OUTPUT
    review = prepare_artifacts(cfg, report_spec_from_profile(cfg), REPORT)
    assert not review.tables
    assert review.checks[0]["status"] == "manual" and "多来源合并" in review.checks[0]["reason"]


def test_empty_both_sources_and_exceeded_bound(tmp_path, monkeypatch):
    cfg = fixture_parts()
    ledgers = cfg["render"]["ledgers"]
    for name in ("north", "south"):
        for sheet in ledgers[name]["sheets"]:
            sheet["row_filter"] = {"key":"code","op":"contains","value":"不存在"}
    path = tmp_path / "empty.xlsx"
    render_ledger(REPORT, cfg["render"], path, full_profile=cfg)
    book = load_workbook(path)
    assert book[OUTPUT].max_row == 1
    book.close()
    cfg = fixture_parts()
    monkeypatch.setattr("terminator.render.ledger_compose.MAX_COMPOSE_ROWS", 5)
    path = tmp_path / "oversize.xlsx"
    with pytest.raises(ValueError, match="未截掉任何行"):
        render_ledger(REPORT, cfg["render"], path, full_profile=cfg)
    assert not path.exists()


def test_business_meaning_and_existing_unit_guidance_repeat_only_at_real_headers(tmp_path):
    cfg = fixture_parts()
    north = cfg["render"]["ledgers"]["north"]["sheets"][0]
    north["columns"][1].update({"note": "只计同月登记且通过核对的事项。", "number_display": {
        "kind": "number", "digits": 0, "suffix": "件", "compact": True,
    }})
    south = cfg["render"]["ledgers"]["south"]["sheets"][0]
    south["columns"][1]["note"] = "原编号以文本保留前导零。"
    path = tmp_path / "meaning.xlsx"
    render_ledger(REPORT, cfg["render"], path, full_profile=cfg)
    book = load_workbook(path)
    for name in (FIRST, FIRST + " (续2)"):
        sheet = book[name]
        assert sheet["B1"].comment.text.splitlines() == [
            "业务说明：只计同月登记且通过核对的事项。",
            "正文的万/亿是显示简写，此列保留原始单位和数值，未换算。",
        ]
        assert sheet["B2"].data_type == "n" and sheet["B2"].value == 1
        assert "件" in sheet["B2"].number_format and sheet["B2"].comment is None
    assert book[SECOND]["B1"].comment.text == "业务说明：原编号以文本保留前导零。"
    assert book[SECOND]["B2"].data_type == "s" and book[SECOND]["B2"].comment is None
    assert book[OUTPUT]["B1"].comment is None
    book.close()
