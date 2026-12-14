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


# ---------- 前导零 ----------


def test_text_column_keeps_leading_zeros(tmp_path: Path) -> None:
    """文本编号 `0012` 读进来必须还是 `0012`，不能变 `12`。

    pandas 默认会把 `'0012'` 推断成数字 `12` —— 一旦丢了就找不回来，
    而报告里看不出哪里不对。
    """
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
    """三种文本类型都要保住，不能只修 keyword。"""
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
    """日期列仍然输出 ISO 字符串，没被文本化搞坏。"""
    path = _xlsx(tmp_path, {"d": ["2026-06-01", "2026-06-02"]})
    _, records = load_excel_files(path, field_aliases={}, field_types={"d": "datetime"})
    assert [r["d"] for r in records] == ["2026-06-01T00:00:00", "2026-06-02T00:00:00"]


# ---------- 转不过去的要说出来 ----------


def test_bad_dates_are_reported_not_silent(tmp_path: Path) -> None:
    """非法日期不能只是变成 null —— 要说清有几处、在哪一行。"""
    path = _xlsx(tmp_path, {"d": ["2026-06-01", "不是日期", "2026-13-45"]})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"d": "datetime"}, report=report
    )
    list(records)  # 必须遍历完，report 才完整

    assert report.has_issues
    summary = report.summary()
    assert summary["byField"]["d"]["不是合法日期"] == 2
    # Excel 行号：表头第 1 行，所以两条坏数据是第 3、4 行
    rows = [ex["row"] for ex in summary["examples"]]
    assert rows == [3, 4]


def test_bad_numbers_are_reported(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, {"amount": ["100", "abc", ""]})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"amount": "number"}, report=report
    )
    list(records)

    # 只有 'abc' 一处：空格本来就是空的，不该算「转不过去」
    assert report.summary()["byField"]["amount"]["不是合法数字"] == 1


def test_empty_cells_are_not_counted_as_failures(tmp_path: Path) -> None:
    """**原本就空的格不算失败。** 那是「没填」，不是「填错了」。

    两者在结果里长得一样（都是 null），但用户要做的事完全不同：
    一个是补数据，一个是改格式。
    """
    path = _xlsx(tmp_path, {"amount": ["", None, "50"]})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"amount": "number"}, report=report
    )
    list(records)
    assert not report.has_issues, report.summary()


def test_clean_file_has_no_report(tmp_path: Path) -> None:
    """反向：全对的文件不能报问题。只测「能报出来」等于没测。"""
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


# ---------- 摘要文案 ----------


def test_summary_message_names_field_and_reason(tmp_path: Path) -> None:
    """文案要能直接读：「哪个字段、什么问题、几处」。"""
    # 长度必须一致（DataFrame 的要求），第二行用空串补位。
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
    """例子最多留 5 条：够定位就行，全留着会把响应撑大。"""
    path = _xlsx(tmp_path, {"d": ["bad"] * 20})
    report = ConversionReport()
    _, records = load_excel_files(
        path, field_aliases={}, field_types={"d": "datetime"}, report=report
    )
    list(records)
    summary = report.summary()
    assert summary["byField"]["d"]["不是合法日期"] == 20
    assert len(summary["examples"]) == 5
