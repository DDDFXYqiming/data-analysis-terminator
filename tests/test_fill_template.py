from __future__ import annotations

import io
import os

import pytest

from terminator.config.profile import read_profile
from terminator.data.excel_loader import load_excel_files
from terminator.data.fill_template import build_template, template_columns, template_filename


def _data(name: str) -> dict:
    return read_profile(os.path.join("profiles", name))["data"]


def _read_back(payload: bytes, data: dict) -> list[dict]:
    """用真实导入路径读回，走的是 `import_data` 内部同一条。"""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "t.xlsx"
        path.write_bytes(payload)
        _total, records = load_excel_files(
            path,
            field_aliases=data.get("field_aliases") or {},
            field_types=data.get("field_types") or {},
        )
        return list(records)


def _fill(payload: bytes, rows: list[list]) -> bytes:
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(payload))
    sheet = book["数据"]
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def test_headers_are_recognized_by_import() -> None:
    """表头必须被导入认成这份档案的字段 —— 否则填完等于白填。"""
    for name in ("mock_library", "mock_compat193"):
        data = _data(name)
        columns = template_columns(data)
        assert columns, f"{name} 算不出任何列"
        expected = {c["field"] for c in columns}
        # 每个必填字段都要出现在模板里，否则导入必失败
        assert set(data.get("required_fields") or []) <= expected


def test_blank_template_yields_zero_records() -> None:
    """空白模板不能造出假记录。

    这是最容易翻的车：说明行/示例行一旦落进数据区，导入就会多出一条垃圾。
    """
    data = _data("mock_library")
    payload = build_template(data)
    assert _read_back(payload, data) == []


def test_filled_template_reads_back_exactly() -> None:
    data = _data("mock_library")
    columns = template_columns(data)
    heads = [c["header"] for c in columns]

    by_field = {c["field"]: c["header"] for c in columns}

    sample_by_field = {
        "loan_date": "2026-07-01",
        "loan_month": "2026-07",
        "branch_name": "东馆",
        "book_category": "文学",
        "reader_type": "学生",
        "title": "示例甲",
    }
    row = [sample_by_field.get(c["field"], "示例") for c in columns]
    row2 = list(row)
    if "branch_name" in by_field:
        row2[heads.index(by_field["branch_name"])] = "西馆"

    payload = _fill(build_template(data), [row, row2])
    records = _read_back(payload, data)

    assert len(records) == 2
    assert records[0]["branch_name"] == "东馆"
    assert records[1]["branch_name"] == "西馆"
    assert records[0]["loan_date"] == "2026-07-01"


def test_alias_header_round_trip() -> None:
    data = _data("mock_library")
    columns = template_columns(data)
    aliased = [c for c in columns if c["header"] != c["field"]]
    assert aliased, "这份档案应该有别名，否则这条测试没有意义"

    heads = [c["header"] for c in columns]
    assert "分馆编号" in heads, "表头必须用别名（原始表头那一侧）"

    row = []
    for h in heads:
        row.append(
            {
                "分馆编号": "BR202601",
                "借阅时间": "2026-01-01 09:00:00",
                "借阅日期": "2026-01-02 09:00:00",
                "借阅内容": "示例内容",
            }.get(h, "示例")
        )
    records = _read_back(_fill(build_template(data), [row]), data)
    assert len(records) == 1
    assert records[0]["branch_code"] == "BR202601", "中文表头必须映射回内部字段名"


def test_undeclared_type_is_not_invented() -> None:
    data = {"required_fields": ["order_date", "amount"]}
    columns = template_columns(data)
    assert columns, "即使没有 field_types，required_fields 也能给出列"
    for col in columns:
        assert col["type"] == "", f"{col['field']} 不该被强行赋予类型"
        assert col["sample"] == "", f"{col['field']} 没有类型就不该给示例值"
        assert "未声明" in col["note"]


def test_numeric_and_date_samples_match_type() -> None:
    """有类型声明时，示例值必须与该类型一致（别给日期列配文字示例）。"""
    data = _data("mock_library")
    by_field = {c["field"]: c for c in template_columns(data)}
    assert by_field["loan_date"]["sample"].startswith("2026-")
    assert by_field["loan_date"]["type"] == "date"


def test_guide_sheet_is_second_and_not_imported() -> None:
    """说明页必须排在第二，导入只读第 0 个 sheet。"""
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(build_template(_data("mock_library"))))
    assert book.sheetnames[0] == "数据"
    assert "填写说明" in book.sheetnames


def test_filename_has_no_path() -> None:
    """下载文件名不能带本机路径。"""
    name = template_filename("mock_library")
    assert "/" not in name and "\\" not in name
    assert name.endswith(".xlsx")


def test_profile_without_any_fields_raises() -> None:
    """既没有 field_types 也没有 required_fields：明确报错，别导出空表。"""
    with pytest.raises(ValueError, match="字段定义"):
        build_template({"required_fields": [], "field_types": {}})


def test_numeric_template_columns():
    columns = template_columns({"field_types": {"price": "float", "units": "integer"}})
    assert isinstance(columns[0]["sample"], float)
    assert isinstance(columns[1]["sample"], int)
    assert all("未声明" not in c["note"] for c in columns)
