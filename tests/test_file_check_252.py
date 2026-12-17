from __future__ import annotations

from terminator.api.file_check import _looks_like_header_row, diagnose

DATA = {
    "field_types": {
        "loan_date": "date",
        "branch_name": "keyword",
        "book_category": "keyword",
        "reader_type": "keyword",
    },
    "required_fields": ["loan_date", "branch_name", "book_category", "reader_type"],
}


def _kinds(result: dict) -> list[str]:
    return [p["kind"] for p in result["problems"]]


def test_empty_file_is_blocking() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=[],
        sample_rows=[],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=DATA,
    )
    assert _kinds(result) == ["empty_file"]
    assert result["problems"][0]["severity"] == "blocking"
    assert "工作表" in result["problems"][0]["fix"]


def test_header_only_reported() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["loan_date", "branch_name"],
        sample_rows=[],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=DATA,
    )
    assert "header_only" in _kinds(result)


def test_header_only_with_blank_sample_rows() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["loan_date", "branch_name"],
        sample_rows=[["", ""], ["", ""]],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=DATA,
    )
    assert "header_only" in _kinds(result)


def test_wrong_sheet_when_data_page_elsewhere() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["说明"],
        sample_rows=[["这是说明页"]],
        sheet_names=["说明", "数据"],
        active_sheet="说明",
        data=DATA,
    )
    assert "wrong_sheet" in _kinds(result)
    problem = next(p for p in result["problems"] if p["kind"] == "wrong_sheet")
    assert "数据" in problem["message"]
    assert "移到最前面" in problem["fix"]


def test_no_wrong_sheet_when_data_page_is_first() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["loan_date", "branch_name"],
        sample_rows=[["2026-06-01", "北湖分馆"]],
        sheet_names=["数据", "说明"],
        active_sheet="数据",
        data=DATA,
    )
    assert "wrong_sheet" not in _kinds(result)


def test_no_wrong_sheet_when_no_page_looks_like_data() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["loan_date", "branch_name"],
        sample_rows=[["2026-06-01", "北湖分馆"]],
        sheet_names=["Sheet1", "Sheet2"],
        active_sheet="Sheet1",
        data=DATA,
    )
    assert "wrong_sheet" not in _kinds(result)


def test_header_row_offset_detected() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["某某图书馆借阅月报", ""],
        sample_rows=[
            ["制表：张三", ""],
            ["借阅日期", "分馆名称"],
            ["2026-06-01", "北湖分馆"],
        ],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=DATA,
    )
    assert "header_row_offset" in _kinds(result)
    problem = next(p for p in result["problems"] if p["kind"] == "header_row_offset")
    assert "第 3 行" in problem["message"]


def test_header_offset_uses_field_names_when_available() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["报表", ""],
        sample_rows=[
            ["loan_date", "branch_name"],
            ["2026-06-01", "北湖分馆"],
        ],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=DATA,
    )
    problem = next(p for p in result["problems"] if p["kind"] == "header_row_offset")
    assert "第 2 行" in problem["message"]


def test_no_offset_when_first_row_is_full() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["loan_date", "branch_name"],
        sample_rows=[["2026-06-01", "北湖分馆"], ["2026-06-02", "南山分馆"]],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=DATA,
    )
    assert "header_row_offset" not in _kinds(result)


def test_blank_header_reported() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["loan_date", "", "branch_name"],
        sample_rows=[["2026-06-01", "x", "北湖"]],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=DATA,
    )
    assert "blank_header" in _kinds(result)
    problem = next(p for p in result["problems"] if p["kind"] == "blank_header")
    assert "第 2 列" in problem["message"]


def test_missing_required_reported() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["借阅日期", "分馆名称"],
        sample_rows=[["2026-06-01", "北湖"]],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=DATA,
    )
    problem = next(p for p in result["problems"] if p["kind"] == "missing_required")
    assert problem["severity"] == "blocking"
    assert "loan_date" in problem["message"]
    assert "这个文件里没有对应字段的列" in problem["message"]


def test_no_missing_required_when_alias_covers_it() -> None:
    data = {**DATA, "field_aliases": {"借阅日期": "loan_date", "分馆名称": "branch_name"}}
    result = diagnose(
        filename="a.xlsx",
        headers=["借阅日期", "分馆名称"],
        sample_rows=[["2026-06-01", "北湖"]],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=data,
    )
    problem = next(p for p in result["problems"] if p["kind"] == "missing_required")
    assert "loan_date" not in problem["message"]
    assert "branch_name" not in problem["message"]


def test_clean_file_has_no_problems() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["loan_date", "branch_name", "book_category", "reader_type"],
        sample_rows=[["2026-06-01", "北湖", "少儿", "教师"]],
        sheet_names=["Sheet1"],
        active_sheet="Sheet1",
        data=DATA,
    )
    assert result["problems"] == []


def test_unsupported_format() -> None:
    result = diagnose(
        filename="a.txt",
        headers=[],
        sample_rows=[],
        sheet_names=[],
        active_sheet=None,
        data=DATA,
    )
    assert _kinds(result) == ["unsupported_format"]
    assert result["format"]["supported"] is False


def test_supported_format_reports_sheet_info() -> None:
    result = diagnose(
        filename="a.xlsx",
        headers=["loan_date"],
        sample_rows=[["2026-06-01"]],
        sheet_names=["Sheet1", "Sheet2"],
        active_sheet="Sheet1",
        data=DATA,
    )
    assert result["format"]["supported"] is True
    assert result["format"]["sheetCount"] == 2
    assert result["format"]["activeSheet"] == "Sheet1"


def test_looks_like_header_row_by_field_names() -> None:
    assert _looks_like_header_row(["loan_date", "branch_name", "x"], {"loan_date", "branch_name"})


def test_looks_like_header_row_by_width() -> None:
    assert _looks_like_header_row(["借阅日期", "分馆名称"], set(), typical_width=2)


def test_short_row_is_not_a_header() -> None:
    assert not _looks_like_header_row(["某某图书馆借阅月报", ""], {"loan_date"}, typical_width=2)
