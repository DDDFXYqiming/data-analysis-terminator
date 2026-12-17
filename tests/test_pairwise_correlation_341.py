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


def test_module_is_registered():
    assert metric_module("pairwise_correlation").__class__.__name__ == "Module"


def test_output_fields_are_declared():
    from terminator.api.modules import get_output_fields

    fields = get_output_fields("pairwise_correlation")
    assert {"rows", "r", "valid", "excluded", "status"} <= set(fields)


def test_issue_sample_r_minus_one():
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
    assert result["valid"] == 3
    assert result["excluded"] == 1


def test_positive_correlation():
    result = _run(
        [{"wait": 1, "score": 1}, {"wait": 2, "score": 2}, {"wait": 3, "score": 3}]
    )
    assert result["r"] == pytest.approx(1.0, abs=1e-6)


def test_zero_is_a_valid_value():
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
    result = _run(
        [
            {"wait": 1, "score": 2},
            {"wait": 2, "score": 4},
            {"wait": 3, "score": 6},
            {"wait": 4, "score": True},
        ]
    )
    assert result["excluded"] == 1, "True 不能被当成 1"


def test_pairs_are_row_aligned_not_column_filtered():
    rows = [
        {"wait": 1, "score": 10},
        {"wait": None, "score": 20},
        {"wait": 3, "score": 30},
        {"wait": 4, "score": None},
    ]
    result = _run(rows)
    assert result["valid"] == 2
    assert result["r"] is None
    assert result["status"] == "insufficient"


def test_insufficient_sample_reports_reason():
    result = _run([{"wait": 1, "score": 2}, {"wait": 2, "score": 4}])
    assert result["r"] is None
    assert result["status"] == "insufficient"
    assert "reason" in result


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
    result = _run(
        [{"wait": i, "score": i * 3} for i in range(1, 20)]
    )
    assert -1.0 <= result["r"] <= 1.0


def test_build_query_returns_none_when_rows_given():
    module = Module()
    definition = _definition(rows=[{"wait": 1, "score": 1}])
    assert module.build_query(definition, {}) is None
