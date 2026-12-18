
import pytest

from terminator.analysis.metrics.execution import execute_metrics
from terminator.data import dataset
from terminator.progress import PreviewCancelled

METRICS = [
    {"id": "copies", "module": "duplicate_groups", "grid_field": "area", "similar_bucket": 3},
    {"id": "topics", "module": "topic_facts", "category_field": "kind"},
]
ROWS = [
    {"area": "A", "content": "相同内容测试", "topic": "借阅", "kind": "借阅证"},
    {"area": "B", "content": "排除示例记录", "topic": "活动", "kind": "活动室"},
    {"area": "A", "content": "相同内容测试", "topic": "借阅", "kind": "图书"},
]


class Client:
    def __init__(self, rows):
        self.rows = rows
        self.searches = []
        self.cleared = []

    def page(self, start):
        self.offset = start + 1
        return {
            "_scroll_id": str(start),
            "hits": {"total": {"value": len(self.rows), "relation": "eq"},
                     "hits": [{"_source": {k: v for k, v in row.items() if k in self.fields}}
                              for row in self.rows[start:start + 1]]},
        }

    def search(self, index, body, scroll):
        self.searches.append(body)
        self.fields = body["_source"]
        return self.page(0)

    def scroll(self, scroll_id, scroll):
        return self.page(self.offset)

    def clear_scroll(self, scroll_id):
        self.cleared.append(scroll_id)


def execute(client, metrics=METRICS, progress=None, **ctx):
    return execute_metrics(client, tuple(m["id"] for m in metrics), metrics,
                           {"es_index": "library", **ctx}, skip_llm=True, on_progress=progress)


@pytest.mark.parametrize("metrics", [METRICS, METRICS[::-1]])
def test_same_filter_reads_once_and_matches_individual_results(metrics):
    client = Client(ROWS)
    events = []
    combined = execute(client, metrics, progress=lambda *e: events.append(e))
    assert combined == {m["id"]: execute(Client(ROWS), [m])[m["id"]] for m in metrics}
    assert len(client.searches) == 1 and client.cleared == ["3"]
    assert {"area", "kind"} <= set(client.fields)
    assert events[-1][:3] == ("metrics", 2, 2)


def test_different_scopes_and_cancellation():
    client = Client(ROWS)
    execute(client, [{**METRICS[0], "scope": "all"}, METRICS[1]], query={"term": {"area": "A"}})
    assert len(client.searches) == 2
    assert client.searches[0]["query"] != client.searches[1]["query"]

    def stop(stage, done, total, message):
        if "已扫描" in message:
            raise PreviewCancelled("取消")

    with pytest.raises(PreviewCancelled):
        execute(client, progress=stop)
    assert client.cleared[-1] == "0"


def test_duckdb_and_es_agree_after_access_filtering(tmp_path):
    profile = tmp_path / "profiles" / "report"
    profile.mkdir(parents=True)
    types = dict.fromkeys(ROWS[0], "string")
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": types,
            "row_filters": [{"field": "area", "op": "eq", "value": "A"}]}
    dataset.publish_rows(profile, data, types, lambda: (len(ROWS), iter(ROWS)), replace=True)
    ctx = {"data_profile": data, "profile_path": str(profile)}
    expected = execute(Client([ROWS[0], ROWS[2]]))
    assert execute(None, **ctx) == expected
    assert execute(None, [{**m, "scope": "all"} for m in METRICS], **ctx) == expected
    with pytest.raises(ValueError, match="字段"):
        execute(None, [{**METRICS[0], "content_field": "missing"}], **ctx)


def test_all_periods_keeps_constraints_and_rejects_custom_dsl(tmp_path):
    profile = tmp_path / "profiles" / "scoped"
    profile.mkdir(parents=True)
    types = {**dict.fromkeys(ROWS[0], "string"), "month": "integer"}
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": types,
            "row_filters": [{"field": "area", "op": "eq", "value": "A"}],
            "month_field": "month", "target_month": "202603"}
    rows = [{**row, "month": 202603 if i == 0 else 202602} for i, row in enumerate(ROWS)]
    dataset.publish_rows(profile, data, types, lambda: (len(rows), iter(rows)), replace=True)
    ctx = {"data_profile": data, "profile_path": str(profile)}
    metrics = [{**METRICS[0], "scope": "all"}, METRICS[1]]
    result = execute(None, metrics, **ctx)
    assert result["copies"] == execute(Client([ROWS[0], ROWS[2]]))["copies"]
    assert result["topics"] == execute(Client(ROWS[:1]))["topics"]
    with pytest.raises(ValueError, match="DSL"):
        execute(None, metrics[:1], query={"term": {"area": "B"}}, **ctx)


def test_process_reuses_slot_after_cancel_and_reloads_profile(tmp_path):
    import json
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from terminator.analysis.preview_worker import PreviewWorker, _ready
    from terminator.api.metric_check import check_profile
    from terminator.config.settings import Settings

    profile = tmp_path / "profiles" / "library"
    profile.mkdir(parents=True)
    types = dict.fromkeys(ROWS[0], "string")
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": types}
    dataset.publish_rows(profile, data, types, lambda: (len(ROWS), iter(ROWS)), replace=True)
    config = {"metrics": METRICS}
    ids = [m["id"] for m in METRICS]
    for name, value in [("data", data), ("metrics", config), ("report", {"metrics": ids})]:
        (profile / (name + ".json")).write_text(json.dumps(value), encoding="utf8")
    snapshot = dataset.current(profile, data)
    events, follower_events = [], []
    first_at_metric, follower_waiting = Event(), Event()

    def cancel(*event):
        events.append(event)
        if event[0] == "metrics":
            first_at_metric.set()
            assert follower_waiting.wait(8)
            raise PreviewCancelled("取消")

    def follower_progress(*event):
        follower_events.append(event)
        if event[-1] == "正在等待明细分析":
            follower_waiting.set()

    worker = PreviewWorker()
    try:
        assert not worker.prepare({"metrics": config}, ())
        assert worker.prepare({"metrics": config}, ids)
        settings = Settings(_env_file=None)
        process_pool = worker._pool
        assert process_pool.submit(_ready).result(timeout=45)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(worker.analyze, str(profile), settings, snapshot, cancel)
            assert first_at_metric.wait(8)
            follower = pool.submit(worker.analyze, str(profile), settings, snapshot, follower_progress)
            with pytest.raises(PreviewCancelled):
                first.result(timeout=8)
            assert follower.result(timeout=8) == execute(Client(ROWS))
        assert events[-1][0] == "metrics" and follower_events[-1][:3] == ("metrics",2,2)
        assert worker._pool is process_pool
        changed = [{"content_field": "missing", **METRICS[0]}, METRICS[1]]
        (profile / "metrics.json").write_text(json.dumps({"metrics": changed}), encoding="utf8")
        with pytest.raises(ValueError, match="missing"):
            worker.analyze(str(profile), settings, snapshot, lambda *e: None)
        findings = check_profile(str(profile))["findings"]
        assert any(f["severity"] == "blocking" and "missing" in f["message"] for f in findings)
        (profile / "metrics.json").write_text(json.dumps(config), encoding="utf8")
        assert worker.analyze(str(profile), settings, snapshot, lambda *e: None) == execute(Client(ROWS))
        assert worker._pool is process_pool
    finally:
        worker.close()


def test_native_es_date_query_is_not_rewritten():
    from datetime import date

    client = Client(ROWS)
    query = {"range": {"created_at": {"gte": date(2026, 1, 1)}}}
    execute(client, query=query)
    assert [s["query"] for s in client.searches] == [query, query]


def test_shared_scan_overlaps_only_the_next_page_and_cleans_up(monkeypatch):
    from threading import Event

    from terminator.analysis.metrics._registry import metric_module
    from terminator.analysis.metrics.standalone._record_scan import RecordCollector

    client = Client(ROWS)
    fetching = Event()
    original = client.scroll
    module = metric_module("duplicate_groups")
    collector = module.record_collector

    def scroll(**kwargs):
        page = original(**kwargs)
        fetching.set()
        return page

    def start(definition, context):
        inner = collector(definition, context)

        def consume(page):
            assert fetching.wait(3)
            assert client.offset == 2
            raise PreviewCancelled("停止消费")

        return RecordCollector(consume, inner.finish)

    client.scroll = scroll
    monkeypatch.setattr(module, "record_collector", start)
    with pytest.raises(PreviewCancelled):
        execute(client)
    assert client.cleared == ["1"]


def test_failed_prefetched_page_cannot_publish_partial_data():
    client = Client(ROWS)

    def scroll(**kwargs):
        page = client.page(1)
        page["timed_out"] = True
        return page

    client.scroll = scroll
    with pytest.raises(RuntimeError):
        execute(client)
    assert client.cleared == ["1"]


def test_report_reuses_scanned_facts_and_completes_model_columns(monkeypatch):
    import json
    from types import SimpleNamespace
    from terminator.analysis.metrics.standalone import duplicate_groups, top_topics

    prompts = []
    def chat(prompt):
        prompts.append(prompt)
        return "借阅|定义" if prompt.startswith("说明") else "甲|原因"

    client = SimpleNamespace(chat=chat, is_available=True)
    monkeypatch.setattr(top_topics, "get_llm_client", lambda: client)
    monkeypatch.setattr(duplicate_groups, "get_llm_client", lambda: client)
    metrics = [{**METRICS[0], "meaning_prompt": "说明{payload}", "reason_prompt": "原因{payload}"},
               METRICS[1]]
    ids = tuple(m["id"] for m in metrics)
    rows = [dict(row, region="甲") for row in ROWS]
    saved = json.loads(json.dumps(execute(Client(rows), metrics), ensure_ascii=False))
    assert not prompts
    actual = Client(rows)
    result = execute_metrics(actual, ids, metrics, {"es_index": "library", "_verified_preview": saved})
    assert not actual.searches and prompts
    reuse_prompts = list(prompts)
    prompts.clear()
    assert result == execute_metrics(Client(rows), ids, metrics, {"es_index": "library"})
    assert prompts == reuse_prompts


def test_failed_preview_metric_is_queried_again():
    saved = execute(Client(ROWS))
    saved["topics"] = {"_error": "unavailable"}
    actual = Client(ROWS)
    result = execute_metrics(actual, ("copies", "topics"), METRICS,
                             {"es_index": "library", "_verified_preview": saved})
    assert len(actual.searches) == 1
    assert result == execute(Client(ROWS))
