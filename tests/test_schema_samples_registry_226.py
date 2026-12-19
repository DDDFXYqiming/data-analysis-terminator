from copy import deepcopy

import pytest

from terminator.api.mock_data import profile_metrics
from terminator.api.schema_samples import _build_cached
from terminator.api.schema_sample_query import SampleSearch, UnsupportedSample


def config():
    return {
        "data": {
            "target_month": "202612", "month_field": "bill", "date_field": "booked",
            "field_types": {"bill": "keyword", "booked": "date", "shop": "keyword",
                            "province": "keyword", "amount": "float", "status": "keyword", "ok": "boolean"},
            "field_aliases": {"门店": "shop", "经营地区": "province"},
        },
        "metrics": {"metrics": [
            {"id": "orders", "module": "count_total"},
            {"id": "shops", "module": "terms_distribution", "field": "shop"},
            {"id": "months", "module": "monthly_comparison", "field": "booked", "scope": "all",
             "breakdowns": {"regions": {"field": "province"}}},
            {"id": "drilldown", "module": "top_hits_by_term", "group_field": "shop", "source_fields": ["shop", "amount"]},
            {"id": "durations", "module": "duration_percentiles", "field": "amount", "percents": [50, 95]},
            {"id": "share", "module": "filtered_share", "field": "status", "hit_field": "status",
             "exclude": ["无效"]},
            {"id": "pivot", "module": "pivot_matrix", "pivot_row_field": "shop", "pivot_column_field": "province",
             "pivot_value_field": "amount", "pivot_hit_field": "ok"},
            {"id": "rank", "module": "within_group_rank", "rank_object_field": "shop",
             "rank_group_field": "province", "rank_measure": "sum", "rank_value_field": "amount"},
            {"id": "draft", "module": "root_causes", "label_field": "shop", "prompt": "NOT-FOR-A-REAL-MODEL"},
            {"id": "bad_source", "module": "history_compare", "source_path": "/synthetic-must-not-be-read.xlsx"},
            {"id": "bad_filter", "module": "filter_count",
             "filter": {"script": {"script": "unsupported_demo_expression"}}},
        ]},
    }


def test_registry_normalizers_share_facts_and_require_no_external_IO(monkeypatch):
    import socket
    from terminator.data import es_client
    from terminator import llm_client

    def forbidden(*args, **kwargs):
        raise AssertionError("示例不得连接外部服务")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(es_client, "create_es_client", forbidden)
    monkeypatch.setattr(llm_client, "get_llm_client", forbidden)
    _build_cached.cache_clear()
    result = profile_metrics(config())
    total = result["orders"]["total"]
    assert total == 12
    assert sum(row["count"] for row in result["shops"]["items"]) == total
    assert all(row["key"].startswith("门店示例") for row in result["shops"]["items"])
    months = result["months"]["buckets"]
    assert [row["key_as_string"] for row in months] == ["2026-11", "2026-12"]
    assert months[-1]["doc_count"] == total
    assert all(sum(child["doc_count"] for child in row["regions"]["buckets"]) == row["doc_count"] for row in months)
    assert all(child["key"].startswith("经营地区示例") for row in months for child in row["regions"]["buckets"])
    durations = result["durations"]
    assert durations["stats"]["count"] == total
    assert 0 < durations["percentiles"]["50.0"] <= durations["percentiles"]["95.0"]
    share = result["share"]
    assert 0 < share["hit_total"] < total
    assert sum(row["count"] for row in share["rows"]) == share["hit_total"]
    assert abs(sum(row["share_hit_pct"] for row in share["rows"]) - 100) < .03
    assert result["rank"]["rows"] and result["pivot"]["rows"]
    assert result["draft"]["root_causes"].startswith("示例中")
    assert "NOT-FOR-A-REAL-MODEL" not in repr(result)
    assert result["bad_source"]["rows"] == result["bad_filter"]["rows"] == []


def test_unknown_queries_and_missing_fields_fail_closed():
    engine = SampleSearch([{"amount": 4, "shop": "自定义示例"}], {"amount": "integer", "shop": "keyword"})
    with pytest.raises(UnsupportedSample):
        engine.search(body={"query": {"bool": {"filter": [
            {"term": {"shop": "不存在"}}, {"script": {"script": "unknown"}},
        ]}}})
    with pytest.raises(UnsupportedSample):
        engine.search(body={"aggs": {"unknown": {"terms": {"field": "region"}}}})
    with pytest.raises(UnsupportedSample):
        engine.search(body={"aggs": {"unknown": {"stats": {"script": "unknown", "field": "amount"}}}})


def test_output_isolated_and_malformed_metric_does_not_poison_siblings():
    cfg = config()
    cfg["metrics"]["metrics"].extend([
        {"id": "bad_projection", "module": "result_projection", "inputs": True},
        {"id": "missing_amount", "module": "pivot_matrix", "pivot_value_field": "bad"},
    ])
    result = profile_metrics(cfg)
    assert result["months"]["buckets"] and result["pivot"]["rows"]
    assert result["bad_projection"]["rows"] == result["missing_amount"]["rows"] == []
    changed = deepcopy(cfg)
    changed["data"]["target_month"] = "202701"
    assert profile_metrics(changed)["months"]["buckets"][-1]["key_as_string"] == "2027-01"


def test_declared_registry_is_explicitly_covered_and_unknowns_remain_safe():
    from terminator.analysis.metrics._registry import get_metric_modules
    from terminator.api.schema_samples import _REAL_SOURCES_ONLY, _SUPPORTED, from_schema
    assert _REAL_SOURCES_ONLY == {"archive_rollforward_series", "classification_review"}
    assert _REAL_SOURCES_ONLY.isdisjoint(_SUPPORTED)
    assert set(get_metric_modules()) == _SUPPORTED | _REAL_SOURCES_ONLY
    cfg = config()
    cfg["metrics"]["metrics"].append({"id":"confirmed_archive_only","module":"archive_rollforward_series",
                                     "inputs":{"source":"months"}})
    cfg["metrics"]["metrics"].append({"id":"confirmed_rules_only","module":"classification_review"})
    sample = from_schema(cfg,cfg["metrics"]["metrics"])
    assert sample["months"]["buckets"] and "confirmed_archive_only" not in sample
    assert "confirmed_rules_only" not in sample
    example = profile_metrics(cfg)
    assert not example["confirmed_archive_only"].get("groupRows")
    assert not example["confirmed_archive_only"].get("history_note")
    assert not example["confirmed_rules_only"].get("candidateRows")
    assert example["confirmed_rules_only"].get("candidates") is None


def test_historical_rows_and_local_lookups_use_only_isolated_examples(monkeypatch):
    from pathlib import Path

    import duckdb

    cfg = config()
    cfg["metrics"]["metrics"] += [
        {"id": "hist", "module": "history_compare", "source_path": "/not-needed/not-a-file.xlsx",
         "theme_field": "shop", "province_field": "province", "content_field": "shop"},
        {"id": "distinct", "module": "explicit_distinct", "distinct_field": "shop"},
        {"id": "join", "module": "lookup_reconcile", "lookup_left_keys": ["shop"],
         "lookup_right_keys": ["档案门店号"], "lookup_columns": ["门店负责人"], "lookup_amount_field": "amount"},
        {"id": "quality", "module": "column_quality", "quality_rules": {"amount": {"type": "number", "min": 1, "max": 25}}},
        {"id": "audit", "module": "source_key_audit", "audit_keys": ["shop"]},
        {"id": "latest", "module": "latest_key_rows", "revision_keys": ["shop"],
         "revision_time": "booked", "revision_amount": "amount"},
        {"id": "clean", "module": "source_cleaning", "clean_field": "shop", "clean_output": "标准门店",
         "clean_aliases": "门店示例甲 => 示例统一门店"},
    ]
    seen = []
    actual_connect = duckdb.connect

    def only_sample(database=":memory:", **kwargs):
        assert kwargs["config"]["enable_external_access"] == "false"
        if database != ":memory:":
            path = Path(database)
            assert path.parent.name.startswith("dat-schema-example-")
            seen.append(path)
        return actual_connect(database, **kwargs)

    monkeypatch.setattr(duckdb, "connect", only_sample)
    result = profile_metrics(cfg, profile_name="generated_226")
    total = result["orders"]["total"]
    assert result["hist"]["rows"] and result["hist"]["available"] and 0 < result["hist"]["total_matches"] == sum(r["count"] for r in result["hist"]["rows"]) <= total
    assert result["hist"]["source_path"] == ""
    assert result["distinct"]["distinct"] == len(result["shops"]["items"])
    assert result["distinct"]["validRows"] == total and not result["distinct"]["approximate"]
    assert result["join"]["mainRows"] == result["join"]["resultRows"] == total
    assert result["join"]["matchingRows"] == total and result["join"]["rows"]
    assert result["quality"]["total"] == result["audit"]["completeRows"] == result["latest"]["beforeRows"] == total
    assert result["latest"]["keptRows"] == result["distinct"]["distinct"]
    assert seen and all(not file.exists() for file in seen)


def test_when_one_optional_sample_builder_throws_canvas_still_returns(monkeypatch):
    from terminator.analysis.metrics._registry import metric_module

    module = metric_module("monthly_comparison")

    def broken(*args, **kw):
        raise RuntimeError("controller unavailable")

    monkeypatch.setattr(module, "normalize", broken)
    _build_cached.cache_clear()
    result = profile_metrics(config())
    assert result["orders"]["total"] == 12
    assert result["months"]["rows"] == []
    assert result["shops"]["items"]


def test_hyphenated_period_and_declared_funnel_steps_use_same_archive_scope():
    cfg = config()
    data = cfg["data"]
    data["target_month"] = "2026-12"
    data["field_types"].pop("bill")
    data["field_types"].update(
        stamp="datetime", customer="keyword", action="keyword", channel="keyword")
    cfg["metrics"]["metrics"].append({
        "id": "funnel", "module": "entry_channel_funnel",
        "event_time_field": "stamp", "event_entity_field": "customer", "event_action_field": "action",
        "entry_channel_field": "channel", "event_steps": ["打开", "确认", "完成"], "window_hours": 1,
    })
    result = profile_metrics(cfg)
    assert len(result["months"]["buckets"]) == 2 and result["orders"]["total"] == 12
    assert result["funnel"]["entity_count"] == 4
    assert result["funnel"]["final_count"] == 4 and result["funnel"]["final_pct"] == 100


@pytest.mark.parametrize("name,expected", [
    ("mock_cafe", 45), ("mock_library", 45), ("mock_gameops", 45), ("mock_e2e_324", 4),
])
def test_renamed_built_in_profiles_do_not_need_any_hard_coded_demo_tables(name, expected):
    from pathlib import Path

    import yaml

    profile = Path(__file__).resolve().parents[1] / "profiles" / name
    cfg = {k: yaml.safe_load((profile / f"{k}.yaml").read_text()) for k in ("data", "metrics")}
    result = profile_metrics(cfg, profile_name="migrated_copy")
    assert len(result) == expected
    missing = [name for name, value in result.items() if (value.get("note") == "mock" or
               not any(v for k, v in value.items() if k != "id"))]
    assert missing == []
    if name != "mock_e2e_324":
        prefix = {"mock_cafe":"cafe", "mock_library":"lib", "mock_gameops":"game"}[name]
        assert all(0 <= bin["key"] <= 23 for bin in result[prefix + "_hour_nested"]["buckets"])
    if name == "mock_e2e_324":
        assert all(result[k]["rows"][0]["order_date"].startswith("2026-06") for k in result if k.startswith("e2e_width"))


def test_scalar_output_and_explicit_derived_formula_use_same_facts():
    cfg = config()
    cfg["metrics"]["metrics"].extend([
        {"id": "cash", "module": "aggregate", "measures": [
            {"key": "amount", "op": "sum", "field": "amount"}, {"key": "records", "op": "count"},
        ]},
        {"id": "average", "module": "metric_formula", "inputs": {"revenue": "cash", "orders": "orders"},
         "formula_expression": "revenue/orders", "formula_bindings": ["revenue=values.amount", "orders=total"]},
    ])
    result = profile_metrics(cfg)
    assert result["cash"]["values"]["records"] == result["orders"]["total"]
    assert result["average"]["status"] == "ok"
    assert result["average"]["value"] == result["cash"]["values"]["amount"] / result["orders"]["total"]


@pytest.mark.parametrize("agg", [
    {"terms": {"field": "name", "script": {"source": "unknown"}}},
    {"terms": {"field": "name", "collect_mode": "unknown"}},
    {"terms": {"field": "name", "include": {"partition": 0}}},
    {"terms": {"sample_hour_field": "stamp", "size": 24}},
    {"multi_terms": {"terms": [{"field": "name"}, {"field": "amount", "missing": 9}]}},
    {"multi_terms": {"terms": [{"field": "name"}, {"field": "amount"}], "missing": 9}},
    {"date_histogram": {"field": "stamp", "calendar_interval": "day", "hard_bounds": {}}},
    {"date_histogram": {"field": "stamp", "calendar_interval": "day", "time_zone": "Europe/Paris"}},
    {"date_histogram": {"field": "stamp", "calendar_interval": "day", "fixed_interval": "1h"}},
    {"top_hits": {"size": 1, "from": 1}},
    {"top_hits": {"size": 1, "script_fields": {"new": {}}}},
    {"top_hits": {"_source": {"includes": ["name"], "excludes": ["amount"]}}},
    {"stats": {"field": "amount", "format": "ignored"}},
    {"range": {"field": "amount", "ranges": [{"from": 0, "gt": 5}]}},
])
def test_sample_dsl_rejects_unimplemented_options_even_on_empty_input(agg):
    engine = SampleSearch([], {"name": "keyword", "stamp": "datetime", "amount": "integer"})
    with pytest.raises(UnsupportedSample):
        engine.search(body={"aggs": {"x": agg}})


def test_fixed_timezones_move_calendar_buckets_and_key_is_utc():
    from datetime import datetime, timezone
    raw = lambda day, hour, minute: datetime(2026, 2, day, hour, minute)
    rows = [{"stamp": raw(28, 17, 59)}, {"stamp": raw(28, 18, 30)}, {"stamp": datetime(2026, 3, 1, 0, 0)}]
    schema = {"stamp": "datetime"}

    def month(zone):
        body = {"aggs": {"months": {"date_histogram": {"field": "stamp", "calendar_interval": "month",
                                                       "time_zone": zone, "format": "yyyy-MM"}}}}
        return SampleSearch(rows, schema).search(body=body)["aggregations"]["months"]["buckets"]

    feb_utc = datetime(2026, 1, 31, 18, 30, tzinfo=timezone.utc)
    mar_utc = datetime(2026, 2, 28, 18, 30, tzinfo=timezone.utc)
    assert [(r["key_as_string"], r["doc_count"]) for r in month("UTC")] == [("2026-02", 2), ("2026-03", 1)]
    assert [(r["key_as_string"], r["key"], r["doc_count"]) for r in month("+05:30")] == [
        ("2026-02", int(feb_utc.timestamp() * 1000), 1),
        ("2026-03", int(mar_utc.timestamp() * 1000), 2),
    ]
    assert [(r["key_as_string"], r["doc_count"]) for r in month("-03:30")] == [("2026-02", 3)]
    row = [{"stamp": datetime(2026, 6, 1, 23, 0)}, {"stamp": datetime(2026, 6, 3, 23, 0)}]
    body = {"aggs": {"days": {"date_histogram": {"field": "stamp", "fixed_interval": "1d",
                                                 "time_zone": "+08:00", "min_doc_count": 0}}}}
    days = SampleSearch(row, schema).search(body=body)["aggregations"]["days"]["buckets"]
    assert [(r["key_as_string"], r["doc_count"]) for r in days] == [
        ("2026-06-02T00:00:00.000+08:00", 1), ("2026-06-03T00:00:00.000+08:00", 0),
        ("2026-06-04T00:00:00.000+08:00", 1),
    ]


def test_range_timezone_and_private_clock_have_no_implicit_fallback():
    from datetime import datetime
    rows = [{"stamp": datetime(2026, 2, 1, 14)}]
    types = {"stamp": "datetime"}
    with pytest.raises(UnsupportedSample):
        SampleSearch(rows, types).search(body={"query": {"range": {"stamp": {
            "gte": "2026-02-02", "time_zone": "+08:00",
        }}}})
    out = SampleSearch(rows, types, allow_builtin_hour=True).search(body={"aggs": {"hours": {
        "terms": {"sample_hour_field": "stamp", "size": 24},
    }}})
    assert out["aggregations"]["hours"]["buckets"] == [{"key": 14, "doc_count": 1}]


def test_portable_and_local_modules_share_one_materialization(monkeypatch):
    from terminator.api import schema_samples
    from terminator.api import schema_sample_adapters as adapters

    cfg = config()
    cfg["metrics"]["metrics"].extend([
        {"id": "distinct", "module": "explicit_distinct", "distinct_field": "shop"},
        {"id": "lookup", "module": "lookup_reconcile", "lookup_left_keys": ["shop"],
         "lookup_right_keys": ["字典门店号"], "lookup_columns": ["负责人"]},
    ])
    calls = []
    insert = adapters.insert_facts
    def measured(db, schema, rows):
        calls.append((tuple(schema), len(rows)))
        return insert(db, schema, rows)
    monkeypatch.setattr(adapters, "insert_facts", measured)
    monkeypatch.setattr(schema_samples, "insert_facts", measured)
    _build_cached.cache_clear()
    baseline = profile_metrics(cfg)
    assert len(calls) == 2   # one fact table and its small unique lookup dictionary
    assert calls[0][1] == 24 and calls[1][0] == ("字典门店号", "负责人")
    assert baseline["pivot"]["totalRecords"] == baseline["distinct"]["validRows"] == baseline["orders"]["total"]
    assert baseline["rank"]["rows"] and baseline["lookup"]["mainRows"] == baseline["orders"]["total"]

    def snapshot_unavailable(*args, **kwargs):
        raise OSError("synthetic test: local sample snapshot unavailable")
    monkeypatch.setattr(schema_samples, "snapshot", snapshot_unavailable)
    calls.clear()
    _build_cached.cache_clear()
    only_memory = profile_metrics(cfg)
    assert len(calls) == 1 and only_memory["distinct"]["rows"] == only_memory["lookup"]["rows"] == []
    for name in set(baseline) - {"distinct", "lookup"}:
        assert only_memory[name] == baseline[name]
    _build_cached.cache_clear()


def test_same_key_builds_once_but_other_profile_and_results_are_isolated(monkeypatch):
    from concurrent.futures import Future, ThreadPoolExecutor
    from threading import Event
    import json

    from terminator.api import schema_samples

    entered, follower_waiting, proceed = Event(), Event(), Event()
    calls = []

    class ObservedFuture(Future):
        def result(self, timeout=None):
            follower_waiting.set()
            return super().result(timeout=timeout)

    def build(key):
        constructor = json.loads(key)[0]["field_aliases"]
        name = next(iter(constructor))
        calls.append(name)
        if name == "当前方案":
            entered.set()
            assert proceed.wait(3)
        return json.dumps({"orders": {"rows": [{"label": name}]}})

    def cfg(label):
        return {"data":{"field_types":{"x":"keyword"},"field_aliases":{label:"x"}}}

    definitions = [{"id":"orders","module":"count_total"}]
    monkeypatch.setattr(schema_samples, "Future", ObservedFuture)
    monkeypatch.setattr(schema_samples, "_build_cached", build)
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(schema_samples.from_schema, cfg("当前方案"), definitions)
        assert entered.wait(2)
        second = pool.submit(schema_samples.from_schema, cfg("当前方案"), definitions)
        assert follower_waiting.wait(2)
        try:
            assert pool.submit(schema_samples.from_schema, cfg("另一个方案"), definitions).result(1) == {
                "orders":{"rows":[{"label":"另一个方案"}]}}
        finally:
            proceed.set()
        a, b = first.result(2), second.result(2)
    assert calls == ["当前方案","另一个方案"]
    assert a == b == {"orders":{"rows":[{"label":"当前方案"}]}}
    a["orders"]["rows"][0]["label"] = "仅此请求修改"
    assert b["orders"]["rows"][0]["label"] == "当前方案"
    assert not schema_samples._pending


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_flight_failure_or_cancellation_wakes_followers_and_allows_retry(monkeypatch, failure):
    from concurrent.futures import Future, ThreadPoolExecutor
    from threading import Event

    from terminator.api import schema_samples

    entered, follower_waiting, proceed = Event(), Event(), Event()
    calls = []

    class ObservedFuture(Future):
        def result(self, timeout=None):
            follower_waiting.set()
            return super().result(timeout=timeout)

    def build(key):
        calls.append(key)
        if len(calls) == 1:
            entered.set()
            assert proceed.wait(2)
            raise failure()
        return '{"orders":{"total":3}}'

    cfg = {"data":{"field_types":{"x":"keyword"}}}
    definitions = [{"id":"orders","module":"count_total"}]
    monkeypatch.setattr(schema_samples, "Future", ObservedFuture)
    monkeypatch.setattr(schema_samples, "_build_cached", build)
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(schema_samples.from_schema, cfg, definitions)
        assert entered.wait(2)
        follower = pool.submit(schema_samples.from_schema, cfg, definitions)
        try:
            assert follower_waiting.wait(2)
        finally:
            proceed.set()
        if issubclass(failure, Exception):
            assert leader.result(2) == {}
        else:
            with pytest.raises(failure):
                leader.result(2)
        assert follower.result(2) == {}
    assert len(calls) == 1 and not schema_samples._pending
    assert schema_samples.from_schema(cfg, definitions) == {"orders":{"total":3}}
    assert len(calls) == 2


def test_duplicate_timeout_and_overload_do_not_restart_or_poison_generation(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from terminator.api import schema_samples

    entered, proceed = Event(), Event()
    calls = []
    def build(key):
        calls.append(key)
        entered.set()
        assert proceed.wait(2)
        return '{"orders":{"total":2}}'

    cfg = {"data":{"field_types":{"x":"keyword"}}}
    definitions = [{"id":"orders","module":"count_total"}]
    monkeypatch.setattr(schema_samples, "_build_cached", build)
    monkeypatch.setattr(schema_samples, "_WAIT_FOR_EXAMPLE_SECONDS", .01)
    monkeypatch.setattr(schema_samples, "_MAX_GENERATING", 1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(schema_samples.from_schema, cfg, definitions)
        assert entered.wait(2)
        try:
            assert pool.submit(schema_samples.from_schema, cfg, definitions).result(1) == {}
            assert schema_samples.from_schema({"data":{"field_types":{"y":"keyword"}}}, definitions) == {}
            monkeypatch.setattr(schema_samples, "_MAX_WAITERS_PER_KEY", 0)
            assert schema_samples.from_schema(cfg, definitions) == {}
            assert len(calls) == 1
        finally:
            proceed.set()
        assert leader.result(2) == {"orders":{"total":2}}
    assert not schema_samples._pending


@pytest.mark.parametrize("source_type", ["text", "keyword"])
def test_declared_keyword_subfield_filters_use_the_same_source_facts(monkeypatch, source_type):
    import socket

    def forbidden(*args, **kwargs):
        raise AssertionError("关键词示例不得请求真实数据源")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    cfg = config()
    cfg["data"]["field_types"]["verification"] = source_type
    cfg["data"]["field_aliases"]["核验状态"] = "verification"
    cfg["data"]["keyword_subfields"] = ["verification"]
    cfg["metrics"]["metrics"] += [
        {"id": "state_totals", "module": "terms_distribution", "field": "verification.keyword"},
        {"id": "verified_count", "module": "filter_count", "field": "verification.keyword",
         "operator": "term", "value": "已核验"},
        {"id": "verified_by_shop", "module": "terms_distribution", "field": "shop",
         "base_filter": {"term": {"verification.keyword": "已核验"}}},
        {"id": "state_rows", "module": "sample_records", "fields": ["shop", "verification"], "size": 24},
        {"id": "undeclared_subfield", "module": "terms_distribution", "field": "shop",
         "base_filter": {"term": {"status.keyword": "已核验"}}},
    ]
    if source_type == "keyword":
        cfg["metrics"]["metrics"].append(
            {"id": "state_raw_totals", "module": "terms_distribution", "field": "verification"}
        )
    result = profile_metrics(cfg)
    total = result["orders"]["total"]
    count = result["verified_count"]["doc_count"]
    assert 0 < count < total
    assert result["verified_count"]["share_pct"] == round(count / total * 100, 2)
    by_shop = result["verified_by_shop"]
    assert by_shop["total"] == sum(row["count"] for row in by_shop["items"]) == count
    by_state = {row["key"]: row["count"] for row in result["state_totals"]["items"]}
    assert by_state["已核验"] == count and sum(by_state.values()) == total
    if source_type == "keyword":
        assert result["state_raw_totals"]["items"] == result["state_totals"]["items"]
    assert sum(row["verification"] == "已核验" for row in result["state_rows"]["rows"]) == count
    assert not result["undeclared_subfield"]["items"]
