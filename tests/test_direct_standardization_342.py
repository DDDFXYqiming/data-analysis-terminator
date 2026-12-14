from __future__ import annotations

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.direct_standardization import Module
from terminator.config.schema import MetricDefinition


def _definition(**params) -> MetricDefinition:
    return MetricDefinition(id="ds", module="direct_standardization", params=params)


def _run(rows, weights, **params):
    module = Module()
    base = {
        "group_field": "group",
        "stratum_field": "stratum",
        "success_field": "successes",
        "denominator_field": "denominator",
        "weights": weights,
        **params,
    }
    return module.normalize(_definition(**base), {}, {"metric_inputs": {"rows": rows}})


SAMPLE = [
    {"group": "甲", "stratum": "简单单", "successes": 81, "denominator": 90},
    {"group": "甲", "stratum": "复杂单", "successes": 5, "denominator": 10},
    {"group": "乙", "stratum": "简单单", "successes": 10, "denominator": 10},
    {"group": "乙", "stratum": "复杂单", "successes": 54, "denominator": 90},
]
HALF = {"简单单": 0.5, "复杂单": 0.5}


# ---------------------------------------------------------------- 验收样例


def test_issue_sample_crude_rates():
    result = _run(SAMPLE, HALF)
    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["甲"]["crude_rate"] == pytest.approx(0.86)
    assert by_group["乙"]["crude_rate"] == pytest.approx(0.64)


def test_issue_sample_standardized_rates():
    result = _run(SAMPLE, HALF)
    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["甲"]["standardized_rate"] == pytest.approx(0.70)
    assert by_group["乙"]["standardized_rate"] == pytest.approx(0.80)


def test_issue_sample_ranking_reversal_is_reported():
    """粗率甲 > 乙，标准化后乙 > 甲 —— 必须显式报出来。"""
    result = _run(SAMPLE, HALF)
    assert result["ranking_reversal"] == ["乙", "甲"]
    assert "名次" in result["reason"]


def test_issue_sample_stratum_detail_allows_recompute():
    result = _run(SAMPLE, HALF)
    for group in ("甲", "乙"):
        layers = [s for s in result["strata"] if s["group"] == group]
        total = sum(s["contribution"] for s in layers)
        target = next(r for r in result["rows"] if r["group"] == group)
        assert total == pytest.approx(target["standardized_rate"], abs=1e-6)


def test_no_reversal_when_order_holds():
    """名次没变时不要乱标 —— 否则「反转」这个字段就没意义了。"""
    rows = [
        {"group": "A", "stratum": "s1", "successes": 90, "denominator": 100},
        {"group": "A", "stratum": "s2", "successes": 90, "denominator": 100},
        {"group": "B", "stratum": "s1", "successes": 10, "denominator": 100},
        {"group": "B", "stratum": "s2", "successes": 10, "denominator": 100},
    ]
    result = _run(rows, {"s1": 0.5, "s2": 0.5})
    assert "ranking_reversal" not in result


# -------------------------------------------------------------------- 权重


def test_weights_must_sum_to_one():
    """合计不是 1 就拒绝，不偷偷归一化 —— 归一化会掩盖「写漏了一层」。"""
    result = _run(SAMPLE, {"简单单": 0.5, "复杂单": 0.4})
    assert result["status"] == "invalid_weights"
    assert "必须等于 1" in result["errors"][0]


def test_negative_weight_is_rejected():
    result = _run(SAMPLE, {"简单单": 1.2, "复杂单": -0.2})
    assert result["status"] == "invalid_weights"
    assert "为负" in result["errors"][0]


def test_non_numeric_weight_is_rejected():
    result = _run(SAMPLE, {"简单单": "一半", "复杂单": 0.5})
    assert result["status"] == "invalid_weights"


def test_missing_weights_table_is_rejected():
    result = _run(SAMPLE, None)
    assert result["status"] == "invalid_weights"
    assert "共同权重" in result["errors"][0]


def test_unequal_weights_are_honoured():
    """权重不等时按权重加权，不是简单平均。"""
    rows = [
        {"group": "A", "stratum": "s1", "successes": 100, "denominator": 100},
        {"group": "A", "stratum": "s2", "successes": 0, "denominator": 100},
    ]
    result = _run(rows, {"s1": 0.75, "s2": 0.25})
    row = result["rows"][0]
    # 1.0*0.75 + 0.0*0.25 = 0.75
    assert row["standardized_rate"] == pytest.approx(0.75)


# ------------------------------------------------------------ 不可比的情况


def test_missing_positive_weight_stratum_is_incomparable():
    """缺一个正权重层就不能算 —— 不补零，那是编数据。"""
    rows = [
        {"group": "甲", "stratum": "简单单", "successes": 90, "denominator": 100},
        {"group": "乙", "stratum": "简单单", "successes": 80, "denominator": 100},
        {"group": "乙", "stratum": "复杂单", "successes": 50, "denominator": 100},
    ]
    result = _run(rows, HALF)
    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["甲"]["status"] == "incomparable"
    assert by_group["甲"]["standardized_rate"] is None
    assert "复杂单" in by_group["甲"]["reason"]
    # 乙的层是齐的，照常算
    assert by_group["乙"]["standardized_rate"] is not None


def test_zero_denominator_stratum_is_incomparable():
    rows = [
        {"group": "A", "stratum": "s1", "successes": 0, "denominator": 0},
        {"group": "A", "stratum": "s2", "successes": 5, "denominator": 10},
    ]
    result = _run(rows, {"s1": 0.5, "s2": 0.5})
    row = result["rows"][0]
    assert row["status"] == "incomparable"
    assert row["standardized_rate"] is None
    assert "分母为零" in row["reason"]


def test_zero_weight_stratum_may_be_absent():
    """权重为 0 的层缺了不影响可比性 —— 它本来就不参与加权。"""
    rows = [
        {"group": "A", "stratum": "s1", "successes": 90, "denominator": 100},
    ]
    result = _run(rows, {"s1": 1.0, "s2": 0.0})
    row = result["rows"][0]
    assert row["status"] == "ok"
    assert row["standardized_rate"] == pytest.approx(0.9)


def test_all_incomparable_reports_status():
    rows = [
        {"group": "A", "stratum": "s1", "successes": 1, "denominator": 10},
    ]
    result = _run(rows, {"s1": 0.5, "s2": 0.5})
    assert result["status"] == "incomparable"


# -------------------------------------------------------------------- 校验


def test_successes_over_denominator_is_rejected():
    """成功数超过分母说明上游字段传反了，不硬算。"""
    rows = [{"group": "A", "stratum": "s1", "successes": 20, "denominator": 10}]
    result = _run(rows, {"s1": 1.0})
    assert result["status"] == "invalid"
    assert result["over_denominator"] == ["A/s1"]


def test_duplicate_group_stratum_is_reported():
    rows = [
        {"group": "A", "stratum": "s1", "successes": 1, "denominator": 10},
        {"group": "A", "stratum": "s1", "successes": 2, "denominator": 10},
    ]
    result = _run(rows, {"s1": 1.0})
    assert result["status"] == "duplicate"
    assert result["duplicate_keys"] == ["A/s1"]


def test_boolean_count_is_not_a_number():
    rows = [{"group": "A", "stratum": "s1", "successes": True, "denominator": 10}]
    result = _run(rows, {"s1": 1.0})
    assert result["status"] == "invalid"


def test_numeric_string_with_thousands_separator():
    rows = [{"group": "A", "stratum": "s1", "successes": "1,234", "denominator": "2,000"}]
    result = _run(rows, {"s1": 1.0})
    assert result["rows"][0]["standardized_rate"] == pytest.approx(0.617)


def test_empty_rows():
    result = _run([], HALF)
    assert result["status"] == "empty"


def test_blank_stratum_falls_back_to_placeholder():
    rows = [
        {"group": "A", "stratum": "", "successes": 5, "denominator": 10},
        {"group": "A", "stratum": None, "successes": 5, "denominator": 10},
    ]
    result = _run(rows, {"(未填)": 1.0})
    # 空串和 None 归到同一层，会算成重复而不是两层
    assert result["status"] == "duplicate"


# -------------------------------------------------------------------- 注册


def test_module_is_registered():
    module = metric_module("direct_standardization")
    assert module is not None
    assert module.module == "direct_standardization"
