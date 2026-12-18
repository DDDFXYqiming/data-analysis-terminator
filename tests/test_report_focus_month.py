from types import SimpleNamespace

import pytest

from terminator.analysis.metrics._report_month import focus_month, selected_pair
from terminator.analysis.metrics.standalone.period_summary import _mom_label
from terminator.analysis.metrics.standalone.trend_stats import Module as TrendStats
from terminator.api.report_period import month_candidates, month_field
from terminator.config.schema import MetricDefinition


THREE_MONTHS = [
    {"month": "2026-09", "count": 1250},
    {"month": "2026-10", "count": 1125},
    {"month": "2026-11", "count": 1512},
]


@pytest.mark.parametrize(("focus", "mom"), [("2026-10", -10.0), ("2026-11", 34.4), ("", 34.4)])
def test_monthly_statistics_and_summary_use_same_selected_pair_without_shrinking_coverage(focus, mom):
    totals = TrendStats()._totals([dict(row) for row in THREE_MONTHS], focus)
    assert totals["total"] == 3887
    assert totals["rows"][-1]["month"] == "2026-11"
    assert totals["mom_pct"] == _mom_label(THREE_MONTHS, focus)["mom_pct"] == mom


def test_missing_month_and_gap_never_fall_back_to_a_different_comparison_period():
    assert selected_pair(THREE_MONTHS, "2026-12") == (None, None)
    sep, nov = THREE_MONTHS[0], THREE_MONTHS[-1]
    assert selected_pair([sep, nov], nov["month"]) == (nov, None)
    assert _mom_label([sep, nov], nov["month"]) == {}
    assert selected_pair([{"month": "2025-12"}, {"month": "2026-01"}], "2026-01")[1] == {"month": "2025-12"}


def test_explicit_date_and_metric_window_do_not_take_the_monthly_focus():
    definition = MetricDefinition(id="t", module="trend_stats", params={"scope": "all"})
    assert focus_month(definition, {"target_month": "202610"}) == "2026-10"
    for bound in ("start_date", "end_date"):
        assert focus_month(definition, {"target_month": "202610", bound: "2026-09-01"}) == ""
    assert focus_month(MetricDefinition(id="t", module="trend_stats", params={"period": "fixed"}), {"target_month": "202610"}) == ""


class Source:
    def __init__(self):
        self.indices = SimpleNamespace(get_mapping=self.mapping)
        self.calls = []

    def options(self, **kwargs):
        return self

    def mapping(self, *, index):
        return {index: {"mappings": {"properties": {"data_month": {"type": "keyword"}}}}}

    def search(self, **kwargs):
        self.calls.append(kwargs)
        return {"timed_out": False, "_shards": {"failed": 0}, "aggregations": {"month_options": {
            "sum_other_doc_count": 0,
            "buckets": [{"key": "202609", "doc_count": 2}, {"key": "202610", "doc_count": 1},
                        {"key": "202613", "doc_count": 1}],
        }}}


def test_month_candidates_same_exact_source_and_row_policy_without_old_focus_filter():
    source = Source()
    data = {"es_index": "allowed", "target_month": "202609",
            "field_types": {"data_month": "keyword", "unit": "keyword"},
            "row_filters": [{"field": "unit", "op": "eq", "value": "north"}]}
    assert month_candidates(data, "other-index", source) == ["202609", "202610"]
    [request] = source.calls
    assert request["index"] == "allowed"
    assert request["query"] == {"bool": {"filter": [{"term": {"unit": "north"}}]}}
    for name in ("*", "allowed,other", "remote:allowed"):
        with pytest.raises(ValueError):
            month_candidates({**data, "es_index": name}, "ignored", source)
    assert not month_field({**data, "history_origin": {"draft": "historical"}})


def test_region_data_missing_in_selected_month_does_not_show_a_newer_month():
    from terminator.analysis.metrics.standalone.region_month import Module

    definition = MetricDefinition(id="r", module="region_month", params={"scope": "all"})
    response = {"aggregations": {"r_month": {"buckets": [
        {"key_as_string": "2026-10", "r": {"buckets": []}},
        {"key_as_string": "2026-11", "r": {"buckets": [{"key": "new", "doc_count": 51}]}},
    ]}}}
    module = Module()
    selected = module.normalize(definition, response, {"target_month": "202610"})
    assert selected["month"] == "2026-10"
    assert selected["rows"] == []
    assert module.normalize(definition, response, {})["rows"][0]["count"] == 51


def test_label_keeps_report_month_separate_from_coverage():
    from terminator.analysis.metrics._report_month import focus_label
    from terminator.render.renderers_core import report_period_label

    data = {"report_focus_month": "2026-10", "totals": THREE_MONTHS}
    assert focus_label(data) == "本期：2026年10月"
    assert report_period_label(data) == "2026年9-11月"
    assert not focus_label({"report_focus_month": "2026-00"})
