from __future__ import annotations

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.target_attainment import Module
from terminator.config.schema import MetricDefinition


def _definition(**params) -> MetricDefinition:
    return MetricDefinition(id="attain", module="target_attainment", params=params)


def _run(rows, **params):
    module = Module()
    base = {"group_field": "store", "actual_field": "actual", "target_field": "target"}
    base.update(params)
    return module.normalize(
        _definition(**base), {}, {"metric_inputs": {"rows": rows}}
    )


# ---------------------------------------------------------------- 验收样例


def test_issue_sample_two_gap_scopes_coexist():
    result = _run(
        [
            {"store": "甲", "actual": 80, "target": 100},
            {"store": "乙", "actual": 60, "target": 50},
        ]
    )
    assert result["status"] == "ok"
    totals = result["totals"]
    assert totals["total_gap"] == 10
    assert totals["per_group_gap"] == 20
    assert totals["total_rate"] == pytest.approx(140 / 150, abs=1e-6)


def test_issue_sample_per_store_rate_and_gap():
    result = _run(
        [
            {"store": "甲", "actual": 80, "target": 100},
            {"store": "乙", "actual": 60, "target": 50},
        ]
    )
    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["甲"]["rate"] == pytest.approx(0.8)
    assert by_group["甲"]["gap"] == 20
    assert by_group["甲"]["ok"] is False
    assert by_group["乙"]["rate"] == pytest.approx(1.2)
    assert by_group["乙"]["gap"] == 0
    assert by_group["乙"]["ok"] is True


def test_issue_sample_upper_direction_over_limit():
    """上限指标：耗时上限 5、实际 7 → 超限 2，且不报百分比。"""
    result = _run(
        [{"store": "A", "actual": 7, "target": 5}],
        direction="upper",
    )
    row = result["rows"][0]
    assert row["gap"] == 2
    assert row["ok"] is False
    assert row["status"] == "over"
    # 「耗时达成 140%」是句反话，上限指标不给达成率
    assert row["rate"] is None


# ------------------------------------------------------------ 两个口径的差别


def test_excess_in_one_group_cannot_cover_another():
    """一家超额不能掩盖另一家的缺口 —— 这是两个口径必须并存的原因。"""
    result = _run(
        [
            {"store": "甲", "actual": 0, "target": 100},
            {"store": "乙", "actual": 1000, "target": 10},
        ]
    )
    totals = result["totals"]
    # 总量上早就够了，但甲一分没做
    assert totals["total_gap"] == 0
    assert totals["per_group_gap"] == 100
    assert totals["failed_groups"] == 1


def test_net_zero_total_still_reports_per_group_gap():
    """总量刚好持平也要报逐组缺口 —— 持平不代表没人欠账。"""
    result = _run(
        [
            {"store": "甲", "actual": 40, "target": 60},
            {"store": "乙", "actual": 60, "target": 40},
        ]
    )
    totals = result["totals"]
    assert totals["total_gap"] == 0
    assert totals["per_group_gap"] == 20


# ------------------------------------------------------------------ 零目标


def test_zero_target_zero_actual_is_met():
    result = _run([{"store": "A", "actual": 0, "target": 0}])
    row = result["rows"][0]
    assert row["ok"] is True
    assert row["status"] == "ok"
    assert row["rate"] is None  # 比值无定义，不写 0 也不写 inf


def test_zero_target_positive_actual_is_over_not_met():
    result = _run([{"store": "B", "actual": 5, "target": 0}])
    row = result["rows"][0]
    assert row["ok"] is False
    assert row["status"] == "no_target"
    assert row["rate"] is None


def test_zero_total_target_does_not_divide():
    result = _run(
        [
            {"store": "A", "actual": 0, "target": 0},
            {"store": "B", "actual": 3, "target": 0},
        ]
    )
    totals = result["totals"]
    assert totals["total_rate"] is None
    assert "total_rate_status" in totals


# -------------------------------------------------------------------- 缺值


def test_missing_target_is_not_zero():
    """目标缺失时不能当 0 —— 当 0 会凭空判「已达标」。"""
    result = _run(
        [
            {"store": "A", "actual": 80, "target": 100},
            {"store": "B", "actual": 60, "target": None},
        ]
    )
    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["B"]["status"] == "missing"
    assert by_group["B"]["gap"] is None
    assert by_group["B"]["ok"] is None
    assert result["totals"]["missing_target"] == 1
    # 只有 A 参与合计
    assert result["totals"]["total_gap"] == 20


def test_missing_actual_is_not_zero():
    """实绩缺失同样不能当 0 —— 当 0 会造出一个 100 的假缺口。"""
    result = _run([{"store": "A", "actual": None, "target": 100}])
    row = result["rows"][0]
    assert row["status"] == "missing"
    assert row["gap"] is None
    assert result["status"] == "insufficient"


def test_all_missing_reports_insufficient():
    result = _run([{"store": "A", "actual": None, "target": None}])
    assert result["status"] == "insufficient"
    assert "reason" in result


def test_empty_input():
    result = _run([])
    assert result["status"] == "empty"
    assert result["rows"] == []


def test_boolean_is_not_a_number():
    """`isinstance(True, int)` 为真 —— 不挡的话 flag 会变成 1 参与计算。"""
    result = _run([{"store": "A", "actual": True, "target": 10}])
    row = result["rows"][0]
    assert row["status"] == "missing"


def test_numeric_string_is_accepted():
    """CSV 来的数字常常是字符串，带千分位也要认。"""
    result = _run([{"store": "A", "actual": "1,234", "target": "2000"}])
    row = result["rows"][0]
    assert row["actual"] == 1234
    assert row["gap"] == 766


# ------------------------------------------------------------ 重复与单位冲突


def test_duplicate_group_is_reported_not_silently_picked():
    """同组出现两次说明上游合并错了，不能悄悄取一行。"""
    result = _run(
        [
            {"store": "A", "actual": 1, "target": 2},
            {"store": "A", "actual": 3, "target": 4},
        ]
    )
    assert result["status"] == "duplicate"
    assert result["duplicate_keys"] == ["A"]
    assert len(result["rows"]) == 1  # 只保留第一行，但不假装没看见


def test_unit_conflict_across_groups_blocks_total():
    """不同组用不同单位时不能加总 —— 「3 单 + 2 件」没有意义。"""
    result = _run(
        [
            {"store": "A", "actual": 1, "target": 2, "unit": "单"},
            {"store": "B", "actual": 1, "target": 2, "unit": "件"},
        ]
    )
    assert result["totals"]["total_gap"] is None
    assert "unit_conflict" in result
    assert "不能相加" in result["reason"]


def test_same_unit_across_groups_still_sums():
    """单位一致时照常加总 —— 别把「有单位」当成「冲突」。"""
    result = _run(
        [
            {"store": "A", "actual": 1, "target": 2, "unit": "单"},
            {"store": "B", "actual": 1, "target": 2, "unit": "单"},
        ]
    )
    assert result["totals"]["total_gap"] == 2
    assert "unit_conflict" not in result


# ------------------------------------------------------------------ 汇总口径


def test_ratio_agg_does_not_sum():
    """比例和均值不能直接相加 —— 会得到没有意义的分母。"""
    result = _run([{"store": "A", "actual": 1, "target": 2}], agg="ratio")
    totals = result["totals"]
    assert totals["total_gap"] is None
    assert totals["total_rate"] is None
    assert "不可相加" in totals["total_gap_status"]


def test_mean_agg_does_not_sum():
    result = _run([{"store": "A", "actual": 1, "target": 2}], agg="mean")
    assert result["totals"]["total_gap"] is None


# -------------------------------------------------------------- 目标单独来源


def test_target_rows_merged_by_key():
    """目标来自另一个指标（计划表），按组键贴到实绩行上。"""
    module = Module()
    result = module.normalize(
        _definition(
            group_field="store",
            actual_field="actual",
            target_field="target",
            target_rows=[
                {"store": "甲", "target": 100},
                {"store": "乙", "target": 50},
            ],
        ),
        {},
        {"metric_inputs": {"actuals": [{"store": "甲", "actual": 80}, {"store": "乙", "actual": 60}]}},
    )
    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["甲"]["target"] == 100
    assert by_group["甲"]["gap"] == 20
    assert by_group["乙"]["target"] == 50


def test_target_rows_missing_group_stays_missing():
    """目标表里没有的组不能补零 —— 补零等于宣布「目标为零且已完成」。"""
    module = Module()
    result = module.normalize(
        _definition(
            group_field="store",
            actual_field="actual",
            target_field="target",
            target_rows=[{"store": "甲", "target": 100}],
        ),
        {},
        {"metric_inputs": {"rows": [{"store": "甲", "actual": 80}, {"store": "丙", "actual": 30}]}},
    )
    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["丙"]["target"] is None
    assert by_group["丙"]["status"] == "missing"


# ------------------------------------------------------------------ 分组开关


def test_no_group_field_treats_all_rows_as_one_group():
    """不分组时整份数据就是一组，标题用「(全部)」。"""
    module = Module()
    result = module.normalize(
        _definition(group_field="", actual_field="actual", target_field="target"),
        {},
        {"metric_inputs": {"rows": [{"actual": 80, "target": 100}]}},
    )
    assert result["rows"][0]["group"] == "(全部)"


def test_blank_group_value_falls_back_to_placeholder():
    result = _run(
        [
            {"store": "", "actual": 10, "target": 20},
            {"store": None, "actual": 5, "target": 20},
        ]
    )
    # 空串和 None 归到同一组，不能分成两组
    assert len(result["rows"]) == 1
    assert result["rows"][0]["group"] == "(未填)"


# -------------------------------------------------------------------- 注册


def test_module_is_registered():
    module = metric_module("target_attainment")
    assert module is not None
    assert module.module == "target_attainment"
