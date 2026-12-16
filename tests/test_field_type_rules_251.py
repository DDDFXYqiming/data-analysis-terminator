from __future__ import annotations

import pytest

from terminator.api.modules import module_schema


def _field_type(module: str) -> str | None:
    """取某个模块 `field` 参数的 `fieldType`。没有该参数返回 None。"""
    schema = module_schema(module) or {}
    for param in schema.get("params") or []:
        if param.get("key") == "field":
            return param.get("fieldType")
    return None


class TestDateAggregationsRequireDate:
    """ES 的日期聚合对非日期字段会直接抛异常 —— 这是 ES 的硬约束。"""

    @pytest.mark.parametrize("module", ["date_histogram", "date_histogram_nested", "date_range", "monthly_comparison"])
    def test_declares_datetime(self, module: str) -> None:
        assert _field_type(module) == "datetime", f"{module}.field 必须是日期型"


class TestTermsAggregationsExcludeDate:
    """词条聚合用日期字段更容易失败（要先有 keyword 子字段）。

    注意这里断言的是 `not_datetime` 而不是 `keyword`：
    带 `.keyword` 子字段的日期列其实能跑，所以只排除一个明确会错的方向，
    剩下的不替用户做主。
    """

    @pytest.mark.parametrize("module", ["terms_distribution", "classified_distribution"])
    def test_declares_not_datetime(self, module: str) -> None:
        assert _field_type(module) == "not_datetime", f"{module}.field 不该收日期列"


class TestUnruledModulesStayUnconstrained:
    def test_count_total_has_no_field_param(self) -> None:
        """没有 field 参数的模块不该凭空长出一个。"""
        schema = module_schema("count_total") or {}
        assert not [p for p in schema.get("params") or [] if p.get("key") == "field"]

    def test_unlisted_module_does_not_get_a_rule(self) -> None:
        """规则表只收「不写就一定会错」的。没登记的模块不能被顺手塞一个。

        这条防的是「为了省事给所有 xxx_field 都加规则」—— 同一个参数名在不同
        模块里要的东西不一样，按名字猜会猜错，而猜错的比不猜更难发现。
        """
        # 找一个 module 有 field 参数、但不在规则表里的
        from terminator.analysis.metrics._registry import get_metric_modules
        from terminator.api.modules import _FIELD_TYPE_RULES  # type: ignore[attr-defined]

        ruled = {m for (m, key) in _FIELD_TYPE_RULES if key == "field"}
        candidates = [
            name
            for name in get_metric_modules()
            if name not in ruled
            and any(p.get("key") == "field" for p in (module_schema(name) or {}).get("params") or [])
        ]
        if not candidates:
            pytest.skip("没有未登记但含 field 参数的模块")
        for name in candidates[:5]:
            assert _field_type(name) is None, f"{name}.field 没登记规则却有 fieldType"


class TestRulesCoverRealModules:
    def test_every_ruled_module_exists(self) -> None:
        """规则表里的模块必须真实存在 —— 改名之后能立刻发现。"""
        from terminator.api.modules import _FIELD_TYPE_RULES  # type: ignore[attr-defined]

        missing = [m for (m, _key) in _FIELD_TYPE_RULES if module_schema(m) is None]
        assert not missing, f"规则表指向了不存在的模块：{missing}"

    def test_rule_values_are_known(self) -> None:
        """只收指标计划校验和字段选择共同支持的取值。"""
        from terminator.api.modules import _FIELD_TYPE_RULES  # type: ignore[attr-defined]

        allowed = {"datetime", "not_datetime", "numeric"}
        bad = {v for v in _FIELD_TYPE_RULES.values() if v not in allowed}
        assert not bad, f"出现了解释不了的规则值：{bad}"
