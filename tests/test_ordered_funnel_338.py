from __future__ import annotations

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.ordered_funnel import Module
from terminator.config.schema import MetricDefinition

STEPS = [
    {"name": "浏览", "match": {"act": "view"}},
    {"name": "加购", "match": {"act": "cart"}},
    {"name": "付款", "match": {"act": "pay"}},
]


def _definition(**params):
    base = {"entity_key": "uid", "time_key": "ts", "steps": STEPS}
    base.update(params)
    return MetricDefinition(id="funnel", module="ordered_funnel", params=base)


def _run(rows, **params):
    return Module().normalize(_definition(**params), {}, {"metric_inputs": {"rows": rows}})


def _issue_rows():
    return [
        {"uid": "甲", "ts": 0, "act": "view"},
        {"uid": "甲", "ts": 1, "act": "cart"},
        {"uid": "甲", "ts": 2, "act": "cart"},
        {"uid": "甲", "ts": 3, "act": "pay"},
        {"uid": "乙", "ts": 0, "act": "view"},
        {"uid": "乙", "ts": 1, "act": "pay"},
        {"uid": "丙", "ts": 0, "act": "cart"},
        {"uid": "丙", "ts": 1, "act": "view"},
        {"uid": "丁", "ts": 0, "act": "view"},
        {"uid": "丁", "ts": 3600, "act": "cart"},
        {"uid": "丁", "ts": 90000, "act": "pay"},
    ]


def test_registered():
    assert metric_module("ordered_funnel").__class__.__name__ == "Module"


def test_output_fields_declared():
    from terminator.api.modules import get_output_fields
    assert "final_rate" in get_output_fields("ordered_funnel")


def test_issue_sample_counts_4_2_1():
    result = _run(_issue_rows(), window_seconds=86400)
    counts = [row["count"] for row in result["rows"]]
    assert counts == [4, 2, 1]


def test_issue_sample_drops_and_rates():
    result = _run(_issue_rows(), window_seconds=86400)
    rows = result["rows"]
    assert rows[0]["dropped"] is None, "首步没有上一步，不能写 0"
    assert rows[0]["drop_rate"] is None
    assert rows[1]["dropped"] == 2
    assert rows[1]["drop_rate"] == pytest.approx(50.0)
    assert rows[2]["dropped"] == 1
    assert rows[2]["drop_rate"] == pytest.approx(50.0)
    assert result["final_rate"] == pytest.approx(25.0)


def test_duplicate_action_does_not_double_count():
    """甲加购两次，只算一次。"""
    rows = [{"uid": "a", "ts": i, "act": "cart"} for i in range(5)]
    rows.insert(0, {"uid": "a", "ts": -1, "act": "view"})
    rows.append({"uid": "a", "ts": 9, "act": "pay"})
    result = _run(rows)
    assert [r["count"] for r in result["rows"]] == [1, 1, 1]


def test_reversed_order_does_not_convert():
    """丙先加购后浏览，不能算一次转化。"""
    rows = [
        {"uid": "丙", "ts": 0, "act": "cart"},
        {"uid": "丙", "ts": 1, "act": "view"},
    ]
    result = _run(rows)
    counts = [r["count"] for r in result["rows"]]
    assert counts[0] == 1, "浏览本身成立"
    assert counts[1] == 0, "浏览在加购之后，不算走完第二步"


def test_same_timestamp_is_not_ordered():
    """同一秒无法判定先后，宁可不算。"""
    rows = [
        {"uid": "a", "ts": 5, "act": "view"},
        {"uid": "a", "ts": 5, "act": "cart"},
    ]
    result = _run(rows)
    assert result["rows"][1]["count"] == 0


def test_window_excludes_late_step():
    """丁 25 小时才付款，24 小时窗口内不算。"""
    rows = [
        {"uid": "丁", "ts": 0, "act": "view"},
        {"uid": "丁", "ts": 3600, "act": "cart"},
        {"uid": "丁", "ts": 90000, "act": "pay"},
    ]
    result = _run(rows, window_seconds=86400)
    counts = [r["count"] for r in result["rows"]]
    assert counts == [1, 1, 0]
    assert result["truncated"] >= 1, "观察期不足要标出来"


def test_no_window_allows_late_step():
    """不配窗口时，25 小时付款也算 —— 反过来验窗口不是写死的。"""
    # 三步都齐全，只是间隔 25 小时。不配窗口就不该拦。
    rows = [
        {"uid": "丁", "ts": 0, "act": "view"},
        {"uid": "丁", "ts": 3600, "act": "cart"},
        {"uid": "丁", "ts": 90000, "act": "pay"},
    ]
    result = _run(rows)
    assert [r["count"] for r in result["rows"]] == [1, 1, 1]


def test_unrelated_events_in_between_are_allowed():
    rows = [
        {"uid": "a", "ts": 0, "act": "view"},
        {"uid": "a", "ts": 1, "act": "comment"},
        {"uid": "a", "ts": 2, "act": "cart"},
    ]
    result = _run(rows)
    assert result["rows"][1]["count"] == 1


def test_entities_never_mix():
    """甲的浏览 + 乙的加购不算一次转化。"""
    rows = [
        {"uid": "甲", "ts": 0, "act": "view"},
        {"uid": "乙", "ts": 1, "act": "cart"},
    ]
    result = _run(rows)
    assert result["rows"][0]["count"] == 1
    assert result["rows"][1]["count"] == 0


def test_missing_entity_and_bad_time_are_reported():
    rows = [
        {"uid": "a", "ts": 0, "act": "view"},
        {"uid": "a", "ts": 1, "act": "cart"},
        {"uid": None, "ts": 2, "act": "view"},
        {"uid": "b", "ts": "not-a-time", "act": "view"},
    ]
    result = _run(rows)
    assert result["missing_key"] == 1
    assert result["bad_time"] == 1
    assert result["rows"][0]["count"] == 1, "坏行不能进分子"


def test_zero_first_step_leaves_rates_empty():
    """首步为 0 时不填率（0/0 无定义）。"""
    result = _run([{"uid": "a", "ts": 0, "act": "nothing"}])
    assert result["rows"][0]["count"] == 0
    assert result["rows"][0]["cumulative_rate"] is None
    assert result["final_rate"] is None


def test_missing_params_are_errors():
    module = Module()
    definition = MetricDefinition(id="f", module="ordered_funnel", params={})
    result = module.normalize(definition, {}, {"metric_inputs": {"rows": [{"a": 1}]}})
    assert result["rows"] == []
    assert result["errors"]


def test_empty_rows_is_an_error():
    result = _run([])
    assert result["rows"] == []
    assert result["errors"]


def test_iso_time_strings_work():
    rows = [
        {"uid": "a", "ts": "2026-01-01T00:00:00", "act": "view"},
        {"uid": "a", "ts": "2026-01-01T01:00:00", "act": "cart"},
    ]
    result = _run(rows)
    assert result["rows"][1]["count"] == 1
