import pytest

from terminator.analysis.metrics import execution
from terminator.analysis.metrics.execution import execute_metrics
from terminator.data.es_client import IncompleteSearch


def _hits(rows, total, cursor):
    return {
        "_scroll_id": cursor,
        "hits": {"hits": [{"_source": row} for row in rows], "total": total},
    }


class Scroll:
    def __init__(self, first, *rest):
        self.first = first
        self.rest = iter(rest)
        self.cleared = []

    def search(self, **_):
        return self.first

    def scroll(self, **_):
        return next(self.rest)

    def clear_scroll(self, *, scroll_id):
        self.cleared.append(scroll_id)


def _run(scan, events, module="topic_facts"):
    return execute_metrics(scan, ("slow_metric",), [{"id": "slow_metric", "module": module}],
                           {"es_index": "synthetic", "query": {"match_all": {}}},
                           skip_llm=True, on_progress=lambda *parts: events.append(parts))["slow_metric"]


def _two_pages(total):
    return Scroll(_hits([{"topic": "甲", "content": "重复样本"}], total, "a"),
                  _hits([{"topic": "乙", "content": "另一类"}], total, "b"),
                  _hits([], total, "c"))


@pytest.mark.parametrize("module", ["topic_facts", "duplicate_groups"])
@pytest.mark.parametrize("relation", ["eq", "gte"])
def test_scan_keeps_metric_counter_separate_from_rows_and_releases_cursor(module, relation, monkeypatch):
    monkeypatch.setattr(execution, "monotonic", lambda: 0)
    events = []
    scan = _two_pages({"value": 2, "relation": relation})
    result = _run(scan, events, module)
    assert result["sample_size"] == 2
    assert scan.cleared == ["c"]
    updates = [event for event in events if "已扫描" in event[-1]]
    assert [event[:3] for event in updates] == [("metrics", 0, 1)] * 3
    assert "本地已处理 0 条" in updates[0][-1]
    assert "本地已处理 1 条" in updates[1][-1]
    assert "正在归并结果" in updates[-1][-1] and "本地已处理 2 条" in updates[-1][-1]
    if relation == "eq":
        assert "已扫描 1/2 条" in updates[0][-1] and "已扫描 2/2 条" in updates[-1][-1]
    else:
        assert "已扫描 1 条" in updates[0][-1] and "已扫描 2 条" in updates[-1][-1]
        assert all("/" not in event[-1] for event in updates)
    assert events[-1][:3] == ("metrics", 1, 1)


def test_empty_scroll_has_zero_rows_without_zero_denominator():
    events = []
    scan = Scroll(_hits([], {"value": 0, "relation": "eq"}, "empty"))
    assert _run(scan, events)["sample_size"] == 0
    assert scan.cleared == ["empty"]
    assert any("没有匹配明细" in event[-1] and "已扫描 0 条" in event[-1] for event in events)
    assert "0/" not in "".join(event[-1] for event in events if "已扫描" in event[-1])


@pytest.mark.parametrize("cause", ["shard", "missing", "overflow"])
def test_incomplete_scroll_never_marks_metric_done_or_produces_partial_result(cause):
    total = {"value": 3 if cause == "missing" else 1, "relation": "eq"}
    first = _hits([{"topic": "甲"}], total, "next")
    last = _hits([{"topic": "乙"}] if cause == "overflow" else [], total, "final")
    if cause == "shard":
        last["_shards"] = {"failed": 1}
    scan = Scroll(first, last)
    events = []
    with pytest.raises(RuntimeError, match="Metric slow_metric failed") as exc:
        _run(scan, events)
    assert isinstance(exc.value.__cause__, IncompleteSearch)
    assert scan.cleared == ["final"]
    assert not any(event[:3] == ("metrics", 1, 1) or "正在归并结果" in event[-1] for event in events)


@pytest.mark.parametrize("total", [{"relation": "gte", "value": 3}, {"relation": "eq", "value": -1}])
def test_invalid_or_unreached_total_is_not_complete(total):
    scan = _two_pages(total)
    with pytest.raises(RuntimeError) as exc:
        _run(scan, [])
    assert isinstance(exc.value.__cause__, IncompleteSearch)
    assert scan.cleared == ["c" if total["relation"] == "gte" else "a"]


def test_missing_cursor_with_more_rows_releases_last_known_cursor():
    total = {"value": 3, "relation": "eq"}
    scan = Scroll(_hits([{"topic": "甲"}], total, "a"), _hits([{"topic": "乙"}], total, None))
    with pytest.raises(RuntimeError) as exc:
        _run(scan, [])
    assert isinstance(exc.value.__cause__, IncompleteSearch)
    assert scan.cleared == ["a"]
