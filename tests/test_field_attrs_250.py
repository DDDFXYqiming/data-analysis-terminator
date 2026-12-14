from __future__ import annotations

import pytest

from terminator.api.fields_io import _apply_fields, normalize_fields
from terminator.api.group_field import semantic_fields


def _row(**kw):
    base = {"name": "字段", "type": "string", "role": "display", "required": False}
    base.update(kw)
    return base


# ---------- 稳定标识 ----------


def test_key_is_derived_from_name_when_missing() -> None:
    """没显式配时按名字推一个，且形状可用作标识。"""
    out = normalize_fields([_row(name="借阅日期")])
    assert out[0]["key"] == "field"  # 中文全部被替换掉，退回兜底名


def test_explicit_key_is_kept() -> None:
    out = normalize_fields([_row(name="借阅日期", key="loan_date")])
    assert out[0]["key"] == "loan_date"


def test_key_survives_display_name_change() -> None:
    before = normalize_fields([_row(name="借阅日期", key="loan_date")])
    after = normalize_fields([_row(name="借书日期", key=before[0]["key"])])
    assert after[0]["key"] == "loan_date"
    assert after[0]["name"] == "借书日期"


def test_key_must_be_identifier_shaped() -> None:
    with pytest.raises(ValueError, match="稳定标识"):
        normalize_fields([_row(key="1bad")])
    with pytest.raises(ValueError, match="稳定标识"):
        normalize_fields([_row(key="有中文")])


def test_duplicate_key_rejected() -> None:
    with pytest.raises(ValueError, match="稳定标识.*重复"):
        normalize_fields([_row(name="a", key="same"), _row(name="b", key="same")])


# ---------- 默认值 ----------


def test_zero_and_false_are_real_values() -> None:
    """0 和 false 是合法默认值，**不是**「没配」。"""
    out = normalize_fields([
        _row(name="n", type="integer", default=0),
        _row(name="b", type="boolean", default=False),
    ])
    assert out[0]["default"] == "0"
    assert out[1]["default"] == "false"


def test_empty_default_means_unset() -> None:
    out = normalize_fields([_row(default=None), _row(name="x", default="")])
    assert [r["default"] for r in out] == ["", ""]


def test_default_must_fit_number_type() -> None:
    with pytest.raises(ValueError, match="不是数字"):
        normalize_fields([_row(type="number", default="abc")])


def test_default_must_fit_date_format() -> None:
    """格式是年月，默认值却写成完整日期 —— 明显填错，要拦。"""
    with pytest.raises(ValueError, match="日期格式"):
        normalize_fields([_row(type="datetime", format="%Y-%m", default="2026-01-01")])


def test_default_ok_when_date_matches_format() -> None:
    out = normalize_fields([_row(type="datetime", format="%Y-%m", default="2026-01")])
    assert out[0]["default"] == "2026-01"


def test_date_format_regexes_match_whitelist() -> None:
    """白名单里每种格式都要能过 —— 否则「格式可选但默认值永远填不进」。"""
    from terminator.api.fields_io import FIELD_DATE_FORMATS, _check_value_fits

    samples = {
        "%Y-%m-%d": "2026-06-15",
        "%Y/%m/%d": "2026/06/15",
        "%Y年%m月%d日": "2026年6月15日",
        "%Y-%m": "2026-06",
        "%Y/%m": "2026/06",
        "%Y年%m月": "2026年6月",
        "%d/%m/%Y": "15/06/2026",
        "%m/%d/%Y": "06/15/2026",
    }
    assert set(samples) == set(FIELD_DATE_FORMATS), "样例表与白名单必须逐条对齐"
    for fmt, value in samples.items():
        assert _check_value_fits(value, "datetime", fmt) == "", f"{fmt} 拒了合法值 {value}"


def test_required_field_cannot_have_default() -> None:
    """必填 + 默认值是硬冲突：会把缺失悄悄补上，掩盖源数据不全。"""
    with pytest.raises(ValueError, match="必填字段.*不能配默认值"):
        normalize_fields([_row(required=True, default="x")])


# ---------- 示例值 ----------


def test_sample_is_never_validated() -> None:
    """示例只用来给人看，不该因为「类型不符」被拒。"""
    out = normalize_fields([_row(type="number", sample="比如 12 左右")])
    assert out[0]["sample"] == "比如 12 左右"


# ---------- 落盘与回读 ----------


def test_round_trip_keeps_new_attributes() -> None:
    fields = normalize_fields([
        _row(name="借阅日期", key="loan_date", type="datetime", format="%Y-%m-%d",
             default="2026-01-01", sample="2026-06-15"),
        _row(name="借阅量", key="cnt", type="number", sample="3"),
    ])
    stored = _apply_fields({"field_types": {}}, fields)
    back = {f["name"]: f for f in semantic_fields(stored)}

    assert back["借阅日期"]["key"] == "loan_date"
    assert back["借阅日期"]["default"] == "2026-01-01"
    assert back["借阅日期"]["sample"] == "2026-06-15"
    assert back["借阅量"]["sample"] == "3"
    assert back["借阅量"]["default"] == "", "没配默认值的不能凭空出现一个"


def test_empty_maps_are_dropped() -> None:
    """一张都没配时不留空表 —— 否则「有没有配」永远为真。"""
    fields = normalize_fields([_row(name="a", key="a")])
    stored = _apply_fields({"field_types": {}}, fields)
    assert "field_defaults" not in stored
    assert "field_samples" not in stored
    assert stored["field_keys"] == {"a": "a"}, "key 每行都有，所以总是非空"


def test_old_profile_without_new_keys_loads() -> None:
    back = semantic_fields({"field_types": {"old_col": "string"}})
    assert back[0]["key"] == ""
    assert back[0]["default"] == ""
    assert back[0]["sample"] == ""


# ---------- 类型白名单不能漂移 ----------


def test_field_types_cover_importer_map() -> None:
    from terminator.api.fields_io import FIELD_TYPES
    from terminator.data.importer import _FIELD_TYPE_MAP

    known = set(_FIELD_TYPE_MAP) - {"empty"}  # empty 是「什么都没声明」，不是可选类型
    missing = known - set(FIELD_TYPES)
    assert not missing, f"这些导入器认识的类型在字段编辑里选不到：{sorted(missing)}"


def test_keyword_round_trips() -> None:
    """`keyword` 既能存也能读 —— 用真实档案里那种配置走一遍。"""
    fields = normalize_fields([
        _row(name="分馆", type="keyword", required=True),
        _row(name="读者类型", type="keyword"),
    ])
    stored = _apply_fields({"field_types": {}}, fields)
    assert stored["field_types"] == {"分馆": "keyword", "读者类型": "keyword"}
    back = {f["name"]: f["type"] for f in semantic_fields(stored)}
    assert back == {"分馆": "keyword", "读者类型": "keyword"}


def test_semantic_field_typeddict_declares_new_keys() -> None:
    from terminator.api.response_types import SemanticField

    declared = set(SemanticField.__annotations__)
    for key in ("key", "default", "sample"):
        assert key in declared, f"SemanticField 没声明 `{key}`，响应里会被静默丢掉"


def test_semantic_fields_returns_new_keys() -> None:
    """值层面也要真的带出来，且没配时是空串不是 None。"""
    stored = _apply_fields({"field_types": {"a": "keyword"}}, normalize_fields([_row(name="a", key="a")]))
    row = semantic_fields(stored)[0]
    assert row["key"] == "a"
    assert row["default"] == ""
    assert row["sample"] == ""
