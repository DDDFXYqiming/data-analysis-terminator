from __future__ import annotations

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.cohort_retention import Module
from terminator.config.schema import MetricDefinition


def _definition(**params):
    base = {"entity_key": "u", "time_key": "t"}
    base.update(params)
    return MetricDefinition(id="cohort", module="cohort_retention", params=base)


def _run(rows, **params):
    return Module().normalize(_definition(**params), {}, {"metric_inputs": {"rows": rows}})


def _issue_rows():
    return [
        {"u": "甲", "t": "2026-01-05"},
        {"u": "乙", "t": "2026-01-20"},
        {"u": "甲", "t": "2026-02-03"},
        {"u": "甲", "t": "2026-02-20"},
        {"u": "丙", "t": "2026-02-10"},
        {"u": "乙", "t": "2026-03-08"},
    ]


def _by_age(result, cohort):
    return {row["age"]: row for row in result["rows"] if row["cohort"] == cohort}


def test_registered():
    assert metric_module("cohort_retention").__class__.__name__ == "Module"


def test_output_fields_declared():
    from terminator.api.modules import get_output_fields
    assert "rows" in get_output_fields("cohort_retention")


def test_january_cohort_50_percent_both_months():
    result = _run(_issue_rows(), observation_end="2026-03", max_age=2)
    jan = _by_age(result, "2026-01")
    assert jan[0]["cohort_size"] == 2
    assert jan[0]["retention_rate"] == pytest.approx(100.0)
    assert jan[1]["retained"] == 1
    assert jan[1]["retention_rate"] == pytest.approx(50.0)
    assert jan[2]["retained"] == 1
    assert jan[2]["retention_rate"] == pytest.approx(50.0)


def test_gap_month_still_counts():
    """乙一月来、二月没来、三月来 → 三月仍算留存（不能套漏斗的连续递增）。"""
    result = _run(_issue_rows(), observation_end="2026-03", max_age=2)
    feb = _by_age(result, "2026-02")
    assert feb[1]["retained"] == 0, "乙二月确实没来"
    assert _by_age(result, "2026-01")[2]["retained"] == 1, "乙三月回来了，算留存"


def test_february_cohort_zero_vs_pending():
    """二月组：第 1 月 0%（真的没人回来），第 2 月 pending（还没到）。"""
    result = _run(_issue_rows(), observation_end="2026-03", max_age=2)
    feb = _by_age(result, "2026-02")
    assert feb[1]["cohort_size"] == 1
    assert feb[1]["retention_rate"] == pytest.approx(0.0), "完整观察且无人回访 → 真的是 0"
    assert feb[1]["observation_status"] == "complete"
    assert feb[2]["retention_rate"] is None, "未到期不能写 0"
    assert feb[2]["observation_status"] == "pending"


def test_zero_and_pending_are_distinguishable():
    result = _run(_issue_rows(), observation_end="2026-03", max_age=2)
    feb = _by_age(result, "2026-02")
    assert feb[1]["retention_rate"] != feb[2]["retention_rate"]
    assert feb[1]["retention_rate"] == 0.0
    assert feb[2]["retention_rate"] is None


def test_denominator_is_fixed_to_cohort_size():
    """分母始终是原组人数，不随月份缩水。"""
    result = _run(_issue_rows(), observation_end="2026-03", max_age=2)
    for row in result["rows"]:
        assert row["cohort_size"] == 2 if row["cohort"] == "2026-01" else row["cohort_size"] == 1


def test_repeat_visits_in_same_month_count_once():
    rows = [
        {"u": "a", "t": "2026-01-01"},
        {"u": "a", "t": "2026-02-01"},
        {"u": "a", "t": "2026-02-15"},
        {"u": "a", "t": "2026-02-28"},
    ]
    result = _run(rows, observation_end="2026-02", max_age=1)
    by = _by_age(result, "2026-01")
    assert by[1]["retained"] == 1, "一个月来三次算一个人"
    assert by[1]["retention_rate"] == pytest.approx(100.0)


def test_each_entity_belongs_to_one_cohort():
    """甲一月和三月都来过，只入一月组。"""
    rows = [
        {"u": "a", "t": "2026-01-01"},
        {"u": "a", "t": "2026-03-01"},
    ]
    result = _run(rows, observation_end="2026-03", max_age=2)
    cohorts = {row["cohort"] for row in result["rows"]}
    assert cohorts == {"2026-01"}
    assert result["cohort_count"] == 1


def test_missing_key_and_bad_time_reported():
    rows = [
        {"u": "a", "t": "2026-01-01"},
        {"u": None, "t": "2026-01-02"},
        {"u": "b", "t": "garbage"},
    ]
    result = _run(rows, observation_end="2026-01")
    assert result["missing_key"] == 1
    assert result["bad_time"] == 1


def test_empty_rows_is_an_error():
    result = _run([])
    assert result["rows"] == []
    assert result["errors"]


def test_missing_params_are_errors():
    module = Module()
    definition = MetricDefinition(id="c", module="cohort_retention", params={})
    result = module.normalize(definition, {}, {"metric_inputs": {"rows": [{"a": 1}]}})
    assert result["rows"] == []
    assert result["errors"]


def test_period_formats_are_normalized():
    """2026/01/05、2026-01-05、2026-01、Unix 秒都要归到同期。"""
    from terminator.analysis.metrics.standalone.cohort_retention import _period_of
    assert _period_of("2026-01-05") == "2026-01"
    assert _period_of("2026/01/05") == "2026-01"
    assert _period_of("2026-01") == "2026-01"
    assert _period_of(1767225600) is not None
    assert _period_of("garbage") is None
    assert _period_of(None) is None
