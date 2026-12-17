from __future__ import annotations

import numbers
from pathlib import Path

import pandas as pd
import pytest

from terminator.data.excel_loader import ConversionReport, load_excel_files


def _xlsx(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "src.xlsx"
    pd.DataFrame(data).to_excel(path, index=False)
    return path


def test_text_column_keeps_leading_zeros(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"code": ["0012", "0034"], "amount": ["100", "200"]})
    _, records = load_excel_files(
        path,
        field_aliases={},
        field_types={"code": "keyword", "amount": "number"},
    )
    rows = list(records)
    assert rows[0]["code"] == "0012"
    assert rows[1]["code"] == "0034"


@pytest.mark.parametrize("type_name", ["keyword", "string", "text"])
def test_all_text_types_keep_zeros(tmp_path: Path, type_name: str) -> None:
    path = _xlsx(tmp_path, {"code": ["007"]})
    _, records = load_excel_files(path, field_aliases={}, field_types={"code": type_name})
    assert list(records)[0]["code"] == "007"


def test_number_column_still_numeric(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"amount": ["100", "200"]})
    _, records = load_excel_files(path, field_aliases={}, field_types={"amount": "number"})
    values = [r["amount"] for r in records]
    assert values == [100, 200]
    assert all(isinstance(v, numbers.Number) for v in values), values


def test_datetime_column_still_typed(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"d": ["2026-06-01", "2026-06-02"]})
    _, records = load_excel_files(path, field_aliases={}, field_types={"d": "datetime"})
    assert [r["d"] for r in records] == ["2026-06-01T00:00:00", "2026-06-02T00:00:00"]


def test_bad_dates_are_reported_not_silent(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"d": ["2026-06-01", "不是日期", "2026-13-45"]})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"d": "datetime"}, report=report
    )
    list(records)

    assert report.has_issues
    summary = report.summary()
    assert summary["byField"]["d"]["不是合法日期"] == 2
    rows = [ex["row"] for ex in summary["examples"]]
    assert rows == [3, 4]


def test_bad_numbers_are_reported(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"amount": ["100", "abc", ""]})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"amount": "number"}, report=report
    )
    list(records)

    assert report.summary()["byField"]["amount"]["不是合法数字"] == 1


def test_empty_cells_are_not_counted_as_failures(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"amount": ["", None, "50"]})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"amount": "number"}, report=report
    )
    list(records)
    assert not report.has_issues, report.summary()


def test_clean_file_has_no_report(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"d": ["2026-06-01"], "amount": ["100"]})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"d": "datetime", "amount": "number"}, report=report
    )
    list(records)
    assert not report.has_issues
    assert report.summary()["message"] == ""


def test_no_report_passed_is_unchanged(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"d": ["不是日期"]})
    _, records = load_excel_files(path, field_aliases={}, field_types={"d": "datetime"})
    assert list(records)[0]["d"] is None


def test_summary_message_names_field_and_reason(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"d": ["x", "y"], "amount": ["z", ""]})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"d": "datetime", "amount": "number"}, report=report
    )
    list(records)
    msg = report.summary()["message"]
    assert "「d」有 2 个值转不过去" in msg
    assert "不是合法日期" in msg
    assert "「amount」有 1 个值转不过去" in msg
    assert "不是合法数字" in msg


def test_examples_are_capped(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"d": ["bad"] * 20})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"d": "datetime"}, report=report
    )
    list(records)
    summary = report.summary()
    assert summary["byField"]["d"]["不是合法日期"] == 20
    assert len(summary["examples"]) == 5
