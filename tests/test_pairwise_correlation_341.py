from __future__ import annotations

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.pairwise_correlation import Module
from terminator.config.schema import MetricDefinition


def _definition(**params) -> MetricDefinition:
    return MetricDefinition(id="corr", module="pairwise_correlation", params=params)


def _run(rows, **params):
    module = Module()
    return module.normalize(_definition(field_x="wait", field_y="score", **params), {}, {"metric_inputs": {"rows": rows}})


# ---------------------------------------------------------------- 注册与声明


def test_module_is_registered():
    assert metric_module("pairwise_correlation").__class__.__name__ == "Module"


def test_output_fields_are_declared():
    from terminator.api.modules import get_output_fields

    fields = get_output_fields("pairwise_correlation")
    assert {"rows", "r", "valid", "excluded", "status"} <= set(fields)


def test_issue_sample_r_minus_one():
    """(0,5)、(1,4)、(2,3)、(3,缺失)：4 行、3 对、排除 1、r = −1。"""
    result = _run(
        [
            {"wait": 0, "score": 5},
            {"wait": 1, "score": 4},
            {"wait": 2, "score": 3},
            {"wait": 3, "score": None},
        ]
    )
    assert result["total"] == 4
    assert result["valid"] == 3
    assert result["excluded"] == 1
    assert result["r"] == pytest.approx(-1.0, abs=1e-6)
    assert result["status"] == "ok"


def test_constant_column_is_not_zero_correlation():
    """把有效评分全改成 4 → 不可计算，**不能是零相关**。"""
    result = _run(
        [
            {"wait": 0, "score": 4},
            {"wait": 1, "score": 4},
            {"wait": 2, "score": 4},
            {"wait": 3, "score": None},
        ]
    )
    assert result["r"] is None, "恒定的列算不出系数，不能给 0"
    assert result["r"] != 0
    assert result["status"] == "constant"
    assert "reason" in result
    # 样本量仍然要如实报出来
    assert result["valid"] == 3
    assert result["excluded"] == 1


def test_positive_correlation():
    result = _run(
        [{"wait": 1, "score": 1}, {"wait": 2, "score": 2}, {"wait": 3, "score": 3}]
    )
    assert result["r"] == pytest.approx(1.0, abs=1e-6)


# ---------------------------------------------------- 零是有效值，缺失不是零


def test_zero_is_a_valid_value():
    """等待 0 分钟是真实观测。把它当缺失会少一对样本、系数就变了。"""
    result = _run(
        [
            {"wait": 0, "score": 5},
            {"wait": 0, "score": 5},
            {"wait": 4, "score": 1},
        ]
    )
    assert result["valid"] == 3, "两个 0 都是有效值"
    assert result["excluded"] == 0


@pytest.mark.parametrize("missing", [None, "", "N/A", "  "])
def test_missing_forms_are_excluded(missing):
    result = _run(
        [
            {"wait": 1, "score": 2},
            {"wait": 2, "score": 4},
            {"wait": 3, "score": 6},
            {"wait": 4, "score": missing},
        ]
    )
    assert result["valid"] == 3
    assert result["excluded"] == 1


def test_boolean_is_not_a_number():
    """`isinstance(True, int)` 为真 —— 不挡会凭空多出一对样本。"""
    result = _run(
        [
            {"wait": 1, "score": 2},
            {"wait": 2, "score": 4},
            {"wait": 3, "score": 6},
            {"wait": 4, "score": True},
        ]
    )
    assert result["excluded"] == 1, "True 不能被当成 1"


# --------------------------------------------------- 配对必须按同一行，不能错位


def test_pairs_are_row_aligned_not_column_filtered():
    """两列各自过滤再对齐会让行错位 —— 这条专门抓那种写法。

    这里 4 行里只有第 1、3 行两列都齐。如果实现是「x 取 [1,3]、y 取 [10,30]
    再按位置配」，会得到 2 对，r 恰好也是 1；但正确做法是**只**取第 1、3 行，
    同样是 2 对。真正的区别在于第 2、4 行不能各自贡献一个值。
    """
    rows = [
        {"wait": 1, "score": 10},   # 两列都有 → 有效
        {"wait": None, "score": 20},  # x 缺 → 排除
        {"wait": 3, "score": 30},   # 两列都有 → 有效
        {"wait": 4, "score": None},  # y 缺 → 排除
    ]
    result = _run(rows)
    assert result["valid"] == 2
    # 2 对不足 MIN_PAIRS(3)，必须明确说样本不够，而不是硬算个 r 出来
    assert result["r"] is None
    assert result["status"] == "insufficient"


def test_insufficient_sample_reports_reason():
    result = _run([{"wait": 1, "score": 2}, {"wait": 2, "score": 4}])
    assert result["r"] is None
    assert result["status"] == "insufficient"
    assert "reason" in result


# ----------------------------------------------------------------- 分组


def test_grouped_rows_include_overall_first():
    result = _run(
        [
            {"wait": 1, "score": 2, "shop": "甲"},
            {"wait": 2, "score": 4, "shop": "甲"},
            {"wait": 3, "score": 6, "shop": "甲"},
            {"wait": 1, "score": 6, "shop": "乙"},
            {"wait": 2, "score": 4, "shop": "乙"},
            {"wait": 3, "score": 2, "shop": "乙"},
        ],
        group_field="shop",
    )
    assert result["grouped"] is True
    labels = [row["group"] for row in result["rows"]]
    assert labels[0] == "", "第一行是总体，group 为空"
    assert set(labels[1:]) == {"甲", "乙"}

    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["甲"]["r"] == pytest.approx(1.0, abs=1e-6)
    assert by_group["乙"]["r"] == pytest.approx(-1.0, abs=1e-6)
    # 每组的有效对是组内的，不是总体的
    assert by_group["甲"]["valid"] == 3


def test_group_with_constant_column_is_constant_not_zero():
    result = _run(
        [
            {"wait": 1, "score": 2, "shop": "甲"},
            {"wait": 2, "score": 4, "shop": "甲"},
            {"wait": 3, "score": 6, "shop": "甲"},
            {"wait": 1, "score": 9, "shop": "乙"},
            {"wait": 2, "score": 9, "shop": "乙"},
            {"wait": 3, "score": 9, "shop": "乙"},
        ],
        group_field="shop",
    )
    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["乙"]["r"] is None
    assert by_group["乙"]["status"] == "constant"
    assert by_group["甲"]["r"] == pytest.approx(1.0, abs=1e-6)


# ----------------------------------------------------------------- 错误路径


def test_missing_field_names_is_an_error():
    module = Module()
    definition = MetricDefinition(id="corr", module="pairwise_correlation", params={})
    result = module.normalize(definition, {}, {"metric_inputs": {"rows": [{"a": 1}]}})
    assert result["rows"] == []
    assert result["status"] == "empty"
    assert result["errors"]


def test_no_rows_is_an_error_not_zero_r():
    result = _run([])
    assert result["rows"] == []
    assert result["status"] == "empty"
    assert result["errors"]


def test_accepts_bare_list_upstream():
    module = Module()
    result = module.normalize(
        _definition(field_x="wait", field_y="score"),
        {},
        {"metric_inputs": {"data": [
            {"wait": 1, "score": 2},
            {"wait": 2, "score": 4},
            {"wait": 3, "score": 6},
        ]}},
    )
    assert result["r"] == pytest.approx(1.0, abs=1e-6)


def test_r_is_clamped_to_unit_interval():
    """浮点误差会给出 1.0000000000000002，必须夹回 [-1, 1]。"""
    result = _run(
        [{"wait": i, "score": i * 3} for i in range(1, 20)]
    )
    assert -1.0 <= result["r"] <= 1.0


def test_build_query_returns_none_when_rows_given():
    """给了明细行就不要另外查 ES。"""
    module = Module()
    definition = _definition(rows=[{"wait": 1, "score": 1}])
    assert module.build_query(definition, {}) is None
