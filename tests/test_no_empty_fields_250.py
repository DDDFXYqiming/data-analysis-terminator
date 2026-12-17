from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from terminator.data.excel_loader import _blank_count, validate_excel_source


def _xlsx(tmp_path: Path, rows: list[dict]) -> Path:
    path = tmp_path / "src.xlsx"
    pd.DataFrame(rows).to_excel(path, index=False)
    return path


def test_default_still_only_checks_header(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, [{"分馆": "A", "借阅日期": None}, {"分馆": "B", "借阅日期": None}])
    result = validate_excel_source(path, ["借阅日期"], {})
    assert result.ok is True, "默认路径不该开始拦空值"


def test_missing_header_still_errors(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, [{"分馆": "A"}])
    result = validate_excel_source(path, ["借阅日期"], {})
    assert result.ok is False
    assert any("缺少必填列「借阅日期」" in e for e in result.errors)


def test_blocks_when_enabled_and_empty_present(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, [{"分馆": "A", "借阅日期": "2026-06-01"}, {"分馆": "B", "借阅日期": None}])
    result = validate_excel_source(path, ["借阅日期"], {}, no_empty_fields=["借阅日期"])
    assert result.ok is False
    msg = " ".join(result.errors)
    assert "借阅日期" in msg, "必须点名是哪一列"
    assert "1 个空单元格" in msg, "必须报具体数量，不写「有空值」这种没法追的话"


def test_passes_when_enabled_and_all_filled(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, [{"借阅日期": "2026-06-01"}, {"借阅日期": "2026-06-02"}])
    result = validate_excel_source(path, ["借阅日期"], {}, no_empty_fields=["借阅日期"])
    assert result.ok is True


def test_blank_string_and_spaces_count_as_empty(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, [{"分馆": "A"}, {"分馆": "   "}, {"分馆": ""}])
    result = validate_excel_source(path, ["分馆"], {}, no_empty_fields=["分馆"])
    assert result.ok is False, "空白字符串必须算空"
    assert "空单元格" in " ".join(result.errors)


def test_spaces_only_series_is_blank() -> None:
    assert _blank_count(pd.Series(["A", "   ", "", "B"])) == 2


def test_uses_alias_column_name(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, [{"branch": None}])
    result = validate_excel_source(
        path,
        ["分馆"],
        {"分馆": "branch"},
        no_empty_fields=["分馆"],
    )
    assert result.ok is False
    assert "分馆" in " ".join(result.errors)


def test_missing_column_not_reported_twice(tmp_path: Path) -> None:
    path = _xlsx(tmp_path, [{"分馆": "A"}])
    result = validate_excel_source(path, ["借阅日期"], {}, no_empty_fields=["借阅日期"])
    assert result.ok is False
    assert sum("借阅日期" in e for e in result.errors) == 1, result.errors


@pytest.mark.parametrize(
    "series,expected",
    [
        (["a", "b"], 0),
        (["a", None], 1),
        (["a", "", "  "], 2),
        ([None, None, None], 3),
        (["0", 0], 0),
        ([False], 0),
    ],
)
def test_blank_count(series: list, expected: int) -> None:
    assert _blank_count(pd.Series(series)) == expected


def test_normalize_fields_keeps_not_empty() -> None:
    from terminator.api.fields_io import normalize_fields

    out = normalize_fields([{"name": "分馆", "type": "string", "notEmpty": True}])
    assert out[0]["notEmpty"] is True
    out2 = normalize_fields([{"name": "分馆", "type": "string"}])
    assert out2[0]["notEmpty"] is False


def test_apply_fields_writes_no_empty_list() -> None:
    from terminator.api.fields_io import _apply_fields, normalize_fields

    fields = normalize_fields([
        {"name": "分馆", "type": "string", "notEmpty": True},
        {"name": "金额", "type": "number"},
    ])
    stored = _apply_fields({"field_types": {}}, fields)
    assert stored["no_empty_fields"] == ["分馆"]


def test_apply_fields_drops_empty_list() -> None:
    from terminator.api.fields_io import _apply_fields, normalize_fields

    stored = _apply_fields({"field_types": {}, "no_empty_fields": ["旧值"]}, normalize_fields([{"name": "分馆", "type": "string"}]))
    assert "no_empty_fields" not in stored


def test_semantic_fields_reports_not_empty() -> None:
    from terminator.api.group_field import semantic_fields

    rows = semantic_fields({"field_types": {"分馆": "string", "金额": "number"}, "no_empty_fields": ["分馆"]})
    by_name = {r["name"]: r for r in rows}
    assert by_name["分馆"]["notEmpty"] is True
    assert by_name["金额"]["notEmpty"] is False


def test_field_roles_does_not_change_adapter() -> None:
    from terminator.data.adapters import ExcelAdapter, get_data_adapter

    profile = {
        "adapter": "excel",
        "field_types": {"分馆": "string"},
        "field_roles": {"分馆": "dimension"},
        "required_fields": ["分馆"],
        "no_empty_fields": ["分馆"],
    }
    adapter = get_data_adapter("excel", profile=profile)
    assert isinstance(adapter, ExcelAdapter), "有 field_roles 也不能换掉适配器"


def test_configured_field_pool_adapter() -> None:
    from terminator.data.adapters import get_data_adapter
    from terminator.data.field_pool import FieldPoolExcelAdapter

    adapter = get_data_adapter("field_pool", profile={"adapter": "field_pool"})
    assert isinstance(adapter, FieldPoolExcelAdapter)


def test_saved_profile_can_still_validate(tmp_path: Path) -> None:
    from terminator.api.fields_io import _apply_fields, normalize_fields
    from terminator.data.adapters import get_data_adapter

    base = {"adapter": "excel", "field_types": {"分馆": "string"}}
    saved = _apply_fields(
        base,
        normalize_fields([{"name": "分馆", "type": "string", "role": "dimension", "notEmpty": True}]),
    )
    adapter = get_data_adapter(saved.get("adapter"), profile=saved)

    good = _xlsx(tmp_path, [{"分馆": "A"}, {"分馆": "B"}])
    assert adapter.validate_source(good).ok is True

    bad = _xlsx(tmp_path, [{"分馆": "A"}, {"分馆": None}, {"分馆": "C"}])
    result = adapter.validate_source(bad)
    assert result.ok is False, "「不许空」在保存过页签的档案上也要生效"
    assert "不许为空" in " ".join(result.errors)
