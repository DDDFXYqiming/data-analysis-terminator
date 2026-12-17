from datetime import datetime, timedelta

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.execution import execute_metrics
from terminator.config.schema import MetricDefinition
from terminator.data.es_client import IncompleteSearch

MODULES = (
    "configurable_daily_overall", "configurable_ranked_group", "daily_top_problems",
    "daily_two_chapter_summary", "daily_anomaly_warning", "sliding_window_warning",
)


def hits():
    day = datetime(2026, 6, 2)
    return [
        {"_source": {"timestamp": (day + timedelta(minutes=minute)).isoformat(), "label": label}}
        for minute, label in [(-90, "A"), (-80, ""), (0, "A"), (5, "B"), (15, "A"), (30, "A"), (31, "A")]
    ]


class Source:
    def __init__(self, rows, fail=None):
        self.rows = rows
        self.fail = fail
        self.offset = 0
        self.searches = 0
        self.cleared = []

    def page(self):
        part = self.rows[self.offset:self.offset + self.size]
        self.offset += len(part)
        page = {
            "_scroll_id": str(self.offset) if part else "end",
            "hits": {"total": {"value": len(self.rows), "relation": "eq"}, "hits": part},
        }
        if not part and self.fail:
            page.update(self.fail)
        return page

    def search(self, *, index, body, scroll=None):
        self.searches += 1
        self.size = body["size"]
        assert body["sort"] == [{"timestamp": {"order": "asc"}}]
        assert "__scroll__" not in body
        self.offset = 0
        return self.page()

    def scroll(self, *, scroll_id, scroll):
        assert scroll_id == str(self.offset)
        return self.page()

    def clear_scroll(self, *, scroll_id):
        self.cleared.append(scroll_id)


def run(source, name, params, events):
    return execute_metrics(
        source, ("daily",), [{"module": name, "id": "daily", **params}],
        {"es_index": "synthetic"}, skip_llm=True, on_progress=lambda *args: events.append(args),
    )["daily"]


@pytest.mark.parametrize("name", MODULES)
@pytest.mark.parametrize("size", [2, 7, 20])
def test_page_size_never_changes_daily_results(name, size):
    params = {"fetch_size": size, "label_field": "label", "window_threshold": 3, "yellow_threshold": 3}
    rows = hits()
    source = Source(rows)
    events = []
    result = run(source, name, params, events)
    expected = metric_module(name).normalize(
        MetricDefinition(id="daily", module=name, params=params),
        {"hits": {"hits": rows}}, {"skip_llm": True},
    )
    assert result == expected
    if name == "daily_anomaly_warning":
        assert result["events"][0]["window_peak"] == 3
    elif name == "sliding_window_warning":
        assert result["events"][0]["trigger_time"] == "2026-06-02T00:30:00"
    else:
        assert (result["daily_total"], result["previous_total"]) == (5, 1)
    assert source.searches == 1 and source.cleared == ["end"]
    assert "已扫描 7/7" in events[-2][-1]


@pytest.mark.parametrize("failure", [{"terminated_early": True}, {"_shards": {"failed": 0, "successful": 1, "total": 2}}])
def test_last_empty_page_failure_rejects_results_and_closes_cursor(failure):
    source = Source(hits(), failure)
    events = []
    with pytest.raises(RuntimeError) as exc:
        run(source, "configurable_daily_overall", {"fetch_size": 2}, events)
    assert isinstance(exc.value.__cause__, IncompleteSearch)
    assert source.cleared == ["end"]
    assert not any(e[:3] == ("metrics", 1, 1) for e in events)


@pytest.mark.parametrize("name", ["daily_top_problems", "daily_two_chapter_summary", "daily_anomaly_warning"])
def test_inclusive_run_end_is_applied_once_in_query_and_normalization(name):
    from terminator.data.query_scope import query_context

    context = query_context("2026-06-02", "2026-06-02", {}, "synthetic")
    module = metric_module(name)
    definition = MetricDefinition(id="daily", module=name, params={})
    assert module.build_query(definition, context)["query"] == {"range": {"timestamp": {"lt": "2026-06-03"}}}
    result = module.normalize(definition, {"hits": {"hits": hits()}}, context)
    assert result["end_date"] == "2026-06-03"
    if name != "daily_anomaly_warning":
        assert (result["daily_total"], result["previous_total"]) == (5, 1)
    override = MetricDefinition(id="daily", module=name, params={"start_date": "2026-06-01", "end_date": "2026-06-02"})
    assert module.build_query(override, context)["query"] == {"range": {"timestamp": {"lt": "2026-06-02"}}}
    assert module.normalize(override, {"hits": {"hits": hits()}}, context)["end_date"] == "2026-06-02"


def test_incomplete_collector_is_not_a_successful_scan(monkeypatch):
    module = metric_module("daily_top_problems")
    monkeypatch.setattr(module, "normalize_hits", lambda definition, stream, context: next(stream))
    source = Source(hits())
    events = []
    with pytest.raises(RuntimeError) as exc:
        run(source, module.module, {"fetch_size": 2}, events)
    assert isinstance(exc.value.__cause__, IncompleteSearch)
    assert source.cleared == ["2"]
    assert not any(e[:3] == ("metrics", 1, 1) for e in events)


@pytest.mark.parametrize("minutes", [0, 1, 30, 1440])
@pytest.mark.parametrize("by_label", [True, False])
def test_rolling_counts_match_inclusive_prefixes(minutes, by_label):
    from random import Random

    from terminator.analysis.metrics.standalone._record_scan import window_counts

    rng = Random(101)
    times = sorted(rng.randrange(0, 130) for _ in range(250))
    records = [{"dt": datetime(2026, 1, 1) + timedelta(minutes=m), "label": rng.choice("ABC")} for m in times]
    actual = list(window_counts(iter(records), minutes, by_label=by_label))
    assert len(actual) == len(records)
    for i, (row, count) in enumerate(actual):
        assert row == records[i]
        cutoff = row["dt"] - timedelta(minutes=minutes)
        assert count == sum(
            other["dt"] >= cutoff and (not by_label or other["label"] == row["label"])
            for other in records[:i + 1]
        )
