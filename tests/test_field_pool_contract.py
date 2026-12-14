from __future__ import annotations

import glob
import os

import pytest

from terminator.config.profile import read_profile
from terminator.data.field_pool import selected_fields
from terminator.data.importer import _FIELD_TYPE_MAP


def _profile_dirs() -> list[str]:
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "profiles")
    out = []
    for path in sorted(glob.glob(os.path.join(root, "*", "data.yaml"))):
        out.append(os.path.basename(os.path.dirname(path)))
    return out


def test_every_real_profile_passes_field_pool() -> None:
    names = _profile_dirs()
    assert names, "没找到任何 profile，测试失去意义"

    failed = {}
    for name in names:
        data = read_profile(os.path.join("profiles", name))["data"]
        if name.startswith("mock_e2e_") and "required_fields" not in data:
            assert "field_types" not in data
            with pytest.raises(ValueError, match="至少选择一列"):
                selected_fields(data)
            continue
        try:
            pool = selected_fields(data)
        except ValueError as exc:
            failed[name] = str(exc)
            continue
        assert pool, f"{name} 的字段池是空的"

    assert not failed, "这些档案的字段池算不出来（等于校验被静默关掉）：\n" + "\n".join(
        f"  {k}: {v}" for k, v in failed.items()
    )


def test_whitelist_matches_import_side() -> None:
    """白名单必须跟着导入侧走，不能另立一套。

    `_FIELD_TYPE_MAP` 是构建 ES 映射的那张表。若这里出现一个它不认识的
    类型，导入时就会把未知值原样丢给 ES。
    """
    from terminator.data import field_pool

    source = field_pool.__file__
    assert source
    # 直接读模块里的实现细节太脆，改为「用实际类型值试一遍」：
    # 每一种导入侧认识的类型都必须被字段池接受。
    base = {
        "required_fields": ["a"],
        "field_aliases": {"a": "a"},
    }
    for type_name in list(_FIELD_TYPE_MAP) + ["date"]:
        data = dict(base, field_types={"a": type_name})
        assert selected_fields(data) == ["a"], f"字段池不认识导入侧的类型 {type_name!r}"


def test_extra_type_declarations_are_allowed() -> None:
    """field_types 比 required_fields 多是常态（派生列、未选中的展示列）。

    全仓 8 个档案的 field_types 全部比 required_fields 多，这不是配置错误。
    """
    data = {
        "required_fields": ["a"],
        "field_types": {"a": "keyword", "derived_col": "number"},
    }
    assert selected_fields(data) == ["a"]


def test_optional_blocks_may_be_absent() -> None:
    """field_roles / field_aliases 没配就是合法档案。

    全仓 10 个档案没有一个配 field_roles；把可选声明当必填，只会让
    所有档案都判定不合法。
    """
    assert selected_fields({"required_fields": ["a"]}) == ["a"]


@pytest.mark.parametrize("bad", ["不存在的类型", "", "catgory"])
def test_unknown_type_value_is_rejected(bad: str) -> None:
    """反方向：不认识的类型值必须被拒，不能因为放宽白名单就全放行。"""
    with pytest.raises(ValueError, match="field_types"):
        selected_fields({"required_fields": ["a"], "field_types": {"a": bad}})


def test_missing_type_for_required_field_is_rejected() -> None:
    """反方向：必填列没有类型声明，要报错（别把「放宽」读成「不管」）。"""
    data = {"required_fields": ["a", "b"], "field_types": {"a": "keyword"}}
    with pytest.raises(ValueError, match="field_types"):
        selected_fields(data)
