from __future__ import annotations

import pytest

from terminator.api.modules import module_schema


def _field_type(module: str) -> str | None:
    schema = module_schema(module) or {}
    for param in schema.get("params") or []:
        if param.get("key") == "field":
            return param.get("fieldType")
    return None


class TestDateAggregationsRequireDate:
    @pytest.mark.parametrize("module", ["date_histogram", "date_histogram_nested", "date_range", "monthly_comparison"])
    def test_declares_datetime(self, module: str) -> None:
        assert _field_type(module) == "datetime", f"{module}.field 必须是日期型"


class TestTermsAggregationsExcludeDate:
    @pytest.mark.parametrize("module", ["terms_distribution", "classified_distribution"])
    def test_declares_not_datetime(self, module: str) -> None:
        assert _field_type(module) == "not_datetime", f"{module}.field 不该收日期列"


class TestUnruledModulesStayUnconstrained:
    def test_count_total_has_no_field_param(self) -> None:
        schema = module_schema("count_total") or {}
        assert not [p for p in schema.get("params") or [] if p.get("key") == "field"]

    def test_unlisted_module_does_not_get_a_rule(self) -> None:
        from terminator.analysis.metrics._registry import get_metric_modules
        from terminator.api.modules import _FIELD_TYPE_RULES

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
        from terminator.api.modules import _FIELD_TYPE_RULES

        missing = [m for (m, _key) in _FIELD_TYPE_RULES if module_schema(m) is None]
        assert not missing, f"规则表指向了不存在的模块：{missing}"

    def test_rule_values_are_known(self) -> None:
        from terminator.api.modules import _FIELD_TYPE_RULES

        allowed = {"datetime", "not_datetime", "numeric"}
        bad = {v for v in _FIELD_TYPE_RULES.values() if v not in allowed}
        assert not bad, f"出现了解释不了的规则值：{bad}"
