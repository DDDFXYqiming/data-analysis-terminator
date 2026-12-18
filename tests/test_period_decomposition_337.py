from __future__ import annotations

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.period_decomposition import MISSING_GROUP
from terminator.config.schema import MetricDefinition


def _definition(**params) -> MetricDefinition:
    return MetricDefinition(id="decomp", module="period_decomposition", params=params)


def _run(before_rows, after_rows, **params):
    module = metric_module("period_decomposition")
    context = {"metric_inputs": {"before": before_rows, "after": after_rows}}
    return module.normalize(_definition(**params), {}, context)


def test_output_fields_are_declared():
    from terminator.api.modules import get_output_fields

    fields = get_output_fields("period_decomposition")
    assert "rows" in fields
    assert {"before_total", "after_total", "delta_total"} <= set(fields)


def test_issue_sample_totals_and_rows():
    result = _run(
        [{"group": "甲", "count": 60}, {"group": "乙", "count": 40}],
        [{"group": "甲", "count": 85}, {"group": "丙", "count": 25}],
    )
    assert result["before_total"] == 100
    assert result["after_total"] == 110
    assert result["delta_total"] == 10
    assert result["increase"] == 50
    assert result["decrease"] == 40

    by_group = {row["group"]: row for row in result["rows"]}
    assert by_group["甲"]["before"] == 60
    assert by_group["甲"]["after"] == 85
    assert by_group["甲"]["delta"] == 25
    assert by_group["甲"]["state"] == "kept"

    assert by_group["乙"]["after"] == 0, "归零组要留在表里"
    assert by_group["乙"]["delta"] == -40
    assert by_group["乙"]["state"] == "removed"

    assert by_group["丙"]["before"] == 0, "新增组上期按 0 计，不是缺行"
    assert by_group["丙"]["delta"] == 25
    assert by_group["丙"]["state"] == "added"


def test_zero_net_still_reports_both_sides():
    result = _run(
        [{"group": "甲", "count": 60}, {"group": "乙", "count": 40}],
        [{"group": "甲", "count": 85}, {"group": "丙", "count": 15}],
    )
    assert result["before_total"] == 100
    assert result["after_total"] == 100
    assert result["delta_total"] == 0
    assert result["increase"] == 40
    assert result["decrease"] == 40

    groups = [row["group"] for row in result["rows"]]
    assert groups == ["甲", "乙", "丙"] or set(groups) == {"甲", "乙", "丙"}
    assert "乙" in groups


def test_rows_sorted_by_absolute_delta():
    result = _run(
        [{"group": "a", "count": 100}, {"group": "b", "count": 100}, {"group": "c", "count": 100}],
        [{"group": "a", "count": 101}, {"group": "b", "count": 60}, {"group": "c", "count": 130}],
    )
    deltas = [abs(row["delta"]) for row in result["rows"]]
    assert deltas == sorted(deltas, reverse=True)


def test_totals_ignore_top_n():
    before = [{"group": str(i), "count": 10} for i in range(5)]
    after = [{"group": str(i), "count": 20} for i in range(5)]
    full = _run(before, after)
    limited = _run(before, after, top_n=2)

    assert len(limited["rows"]) == 2
    assert limited["rows_omitted"] == 3
    assert limited["before_total"] == full["before_total"] == 50
    assert limited["after_total"] == full["after_total"] == 100
    assert limited["delta_total"] == full["delta_total"] == 50
    assert limited["increase"] == full["increase"] == 50


def test_missing_counts_refuse_rather_than_skip():
    result = _run(
        [{"group": "甲", "count": 60}],
        [{"group": "甲", "count": 85}, {"group": "丙", "count": None}],
    )
    assert result["rows"] == []
    assert result["after_total"] is None
    assert any("本期" in err for err in result["errors"])


def test_empty_upstream_is_an_error_not_zero():
    result = _run([], [{"group": "甲", "count": 5}])
    assert result["rows"] == []
    assert result["before_total"] is None
    assert result["errors"]


def test_missing_group_gets_its_own_row():
    result = _run(
        [{"group": "甲", "count": 10}, {"group": None, "count": 3}],
        [{"group": "甲", "count": 12}, {"group": None, "count": 3}],
    )
    groups = {row["group"]: row for row in result["rows"]}
    assert MISSING_GROUP in groups
    assert groups[MISSING_GROUP]["before"] == 3
    assert result["before_total"] == 13


def test_duplicate_group_rows_are_summed():
    result = _run(
        [{"group": "甲", "count": 10}, {"group": "甲", "count": 5}],
        [{"group": "甲", "count": 20}],
    )
    assert result["before_total"] == 15
    row = result["rows"][0]
    assert row["before"] == 15
    assert row["delta"] == 5


def test_boolean_is_not_a_count():
    result = _run(
        [{"group": "甲", "count": True}],
        [{"group": "甲", "count": 5}],
    )
    assert result["rows"] == []
    assert result["before_total"] is None


def test_truncated_upstream_is_flagged():
    result = _run(
        {"rows": [{"group": "甲", "count": 10}], "sum_other_doc_count": 7},
        [{"group": "甲", "count": 12}],
    )
    assert result["truncated"] is True
    assert result["delta_total"] == 2


def test_not_truncated_by_default():
    result = _run([{"group": "甲", "count": 1}], [{"group": "甲", "count": 1}])
    assert result["truncated"] is False


@pytest.mark.parametrize("key", ["doc_count", "count", "total"])
def test_accepts_common_count_keys(key):
    result = _run(
        [{"group": "甲", key: 10}],
        [{"group": "甲", key: 14}],
    )
    assert result["delta_total"] == 4


def test_accepts_bare_list_as_upstream():
    module = metric_module("period_decomposition")
    result = module.normalize(
        _definition(),
        {},
        {"metric_inputs": {"before": [{"group": "甲", "count": 1}],
                           "after": [{"group": "甲", "count": 3}]}},
    )
    assert result["delta_total"] == 2


def test_accepts_custom_group_and_count_keys():
    result = _run(
        [{"channel": "甲", "orders": 10}],
        [{"channel": "甲", "orders": 12}],
        group_key="channel",
        count_key="orders",
    )
    assert result["rows"][0]["group"] == "甲"
    assert result["delta_total"] == 2


def test_build_query_is_none_when_upstream_given():
    module = metric_module("period_decomposition")
    definition = _definition(time_field="created_at", group_field="channel.keyword")
    assert module.build_query(definition, {"metric_inputs": {"before": []}}) is None


def test_build_query_builds_two_period_queries():
    module = metric_module("period_decomposition")
    definition = _definition(
        time_field="created_at",
        group_field="channel.keyword",
        before_start="2026-10-01",
        before_end="2026-11-01",
        after_start="2026-11-01",
        after_end="2026-12-01",
    )
    query = module.build_query(definition, {})
    assert set(query) == {"before", "after"}
    assert query["before"]["aggs"]["by_group"]["terms"]["field"] == "channel.keyword"
    filters = query["after"]["query"]["bool"]["filter"]
    assert any("range" in f for f in filters)


def test_normalize_reads_es_response_when_no_upstream():
    module = metric_module("period_decomposition")
    response = {
        "before": {"aggregations": {"by_group": {"buckets": [{"key": "甲", "doc_count": 10}]}}},
        "after": {"aggregations": {"by_group": {"buckets": [{"key": "甲", "doc_count": 15}]}}},
    }
    result = module.normalize(_definition(), response, {})
    assert result["delta_total"] == 5
