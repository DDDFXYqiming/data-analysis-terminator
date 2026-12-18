from __future__ import annotations

import csv
import os
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.portable.legacy import LOCAL_ADAPTERS
from terminator.config.schema import MetricDefinition
from terminator.data import dataset
from terminator.data.query_scope import query_context

TYPES = {"ref": "keyword", "region": "keyword", "at": "date", "group": "keyword", "month_id": "keyword"}
ROWS = [
    ("r1", "甲", "2026-01-01", "B", "202601"),
    ("r2", "甲", "2026-01-31", "A", "202601"),
    ("r3", "甲", "2026-01-31", None, "202601"),
    ("r4", "甲", "2026-03-01", "B", "202603"),
    ("r5", "甲", "2026-03-31", "B", "202603"),
    ("r6", "甲", "2026-04-01", "A", "202604"),
    ("r7", "乙", "2026-02-01", "A", "202602"),
    ("r8", "甲", None, "A", "202604"),
]
GROUP = {"id": "month_groups", "module": "date_histogram_nested", "scope": "all", "field": "at",
         "calendar_interval": "month", "sub_agg": {"type": "terms", "field": "group", "size": 2},
         "sub_agg_name": "by_group"}
TREND = {"id": "trend", "module": "trend_stats", "scope": "all", "field": "at", "calendar_interval": "month",
         "growth_threshold": 30, "anomaly_threshold": 20}


def config(**overrides):
    return {"adapter": "field_pool", "field_types": TYPES, "required_fields": list(TYPES), "date_field": "at",
            "month_field": "month_id", "identity_fields": ["ref"], **overrides}


def write_csv(path, rows=ROWS):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(TYPES)
        w.writerows(rows)


@pytest.fixture
def local(tmp_path):
    path = tmp_path / "profiles" / "scope"
    path.mkdir(parents=True)
    data = config(engine="duckdb", dataset_id=dataset.new_id())
    src = tmp_path / "source.csv"
    write_csv(src)
    dataset.import_local(path, data, src, replace=True)
    return path, data, src


def limited(data):
    return {**data, "row_filters": [{"field": "region", "op": "eq", "value": "甲"}]}


def run(data, path, metrics=(GROUP, TREND), es=None, start=None, end=None):
    context = {**query_context(start, end, data, ""), "data_profile": data, "profile_path": str(path)}
    return execute_metrics(es, tuple(m["id"] for m in metrics), list(metrics), context)


def test_three_real_builtin_templates_use_these_scalar_plans():
    root = Path(__file__).resolve().parents[1] / "profiles"
    fields = [("mock_library", "loan_date", "branch_name"), ("mock_cafe", "order_date", "store_name"),
              ("mock_gameops", "login_date", "server_name")]
    for name, day, group in fields:
        data = yaml.safe_load((root / name / "data.yaml").read_text(encoding="utf-8"))
        metrics = yaml.safe_load((root / name / "metrics.yaml").read_text(encoding="utf-8"))["metrics"]
        by_group = next(metric for metric in metrics if metric["module"] == "date_histogram_nested")
        plain_trend = next(metric for metric in metrics if metric["module"] == "trend_stats" and not metric.get("group_field"))
        for m, expected in ((by_group, {day, group}), (plain_trend, {day})):
            adapter = LOCAL_ADAPTERS[m["module"]]
            m = MetricDefinition(id=m["id"], module=m["module"], params={k: v for k, v in m.items() if k not in {"id", "module"}})
            plan = adapter.plan(adapter.prepare(m, {"data_profile": data}))
            assert plan.fields() == expected


def test_monthly_denominator_focus_zero_month_and_ties(local):
    path, data, _ = local
    results = run(limited(data), path)
    buckets = results["month_groups"]["buckets"]
    assert [x["doc_count"] for x in buckets] == [3, 0, 2, 1]
    assert buckets[0]["by_group"]["buckets"] == [{"key": "A", "doc_count": 1}, {"key": "B", "doc_count": 1}]
    assert buckets[1]["by_group"]["buckets"] == []
    assert results["trend"]["total"] == 6
    assert [r["mom_pct"] for r in results["trend"]["rows"]] == [None, -100, None, -50]
    assert run({**limited(data), "target_month": "202602"}, path)["trend"]["latest"]["count"] == 0
    result = run({**limited(data), "target_month": "202606"}, path)["trend"]
    assert result["latest"] == {} and result["mom_pct"] is None and result["coverage_end"] == "2026-04"
    current = [{**m, "scope": "current"} for m in (GROUP, TREND)]
    window = run(limited(data), path, current, start="2026-03-01", end="2026-03-31")
    assert [r["count"] for r in window["trend"]["rows"]] == [2]
    empty = run(limited(data), path, current, start="2026-06-01", end="2026-06-30")
    assert empty["month_groups"]["buckets"] == [] and empty["trend"]["rows"] == []


def test_rejects_semantic_changes_before_use(local):
    path, data, _ = local
    for metric, match in [
        ({**TREND, "stats_field": "amount"}, "数值均值"), ({**TREND, "group_field": "group"}, "分组趋势"),
        ({**GROUP, "sub_agg": {"type": "nested", "field": "group"}}, "嵌套子文档"),
        ({**GROUP, "sub_agg": {**GROUP["sub_agg"], "order": "key"}}, "自定义子聚合"),
        ({**GROUP, "calendar_interval": "day"}, "只支持按月"), ({**GROUP, "field": "timestamp"}, "纯日期"),
    ]:
        with pytest.raises(ValueError, match=match):
            run(data, path, [metric])
    with pytest.raises(ValueError, match="UTC"):
        run({**data, "timezone": "+08:00"}, path)
    with pytest.raises(ValueError, match="多值"):
        run({**data, "field_types": {**TYPES, "group": "string_list"}}, path)
    with pytest.raises(RuntimeError, match="分片近似"):
        run(data, path, [{**GROUP, "sub_agg": {**GROUP["sub_agg"], "size": 1}}])


def test_real_engines_and_native_multishard_truncation(local):
    url = os.getenv("DAT_DUAL665_TEST_ES")
    if not url:
        pytest.skip("Requires a disposable isolated Elasticsearch 8.x")
    with Elasticsearch(url) as es:
        assert es.info()["cluster_name"] == "dat-b-665-isolated"
        name = "dat-b-665-calendar-" + uuid4().hex
        path, data, src = local
        mapping = {"properties": {name: {"type": kind} for name, kind in TYPES.items()}}
        es.indices.create(index=name, settings={"number_of_shards": 2, "number_of_replicas": 0}, mappings=mapping)
        alias = name + "-scope"
        try:
            es.indices.put_alias(index=name, name=alias, filter={"term": {"region": "甲"}})
            remote = config(engine="elasticsearch", es_index=alias)
            bulk(es, ({"_index": name, "_id": row[0], "_source": dict(zip(TYPES, row))} for row in ROWS), refresh=True)
            for month in (None, "202602", "202604", "202606"):
                configs = ({"target_month": month} if month else {})
                expected = run({**remote, **configs}, path, es=es)
                actual = run({**limited(data), **configs}, path)
                # Private proof records the actual native index and raw ES query; it is not
                # part of the portable result and must never be synthesized by the local adapter.
                assert expected["trend"].pop("_province_scope")["module"] == "trend_stats"
                assert "_province_scope" not in actual["trend"]
                delta = {m: {k: (expected[m].get(k), actual[m].get(k))
                             for k in expected[m].keys() | actual[m].keys() if expected[m].get(k) != actual[m].get(k)}
                         for m in expected if expected[m] != actual[m]}
                assert actual == expected, (month, delta)

            # Both actual shards return only a fraction of their labels in native terms.
            # No approximation is accepted as an equivalent local answer.
            routed = {}
            for k in range(40):
                routing = str(k)
                shard = es.search_shards(index=name, routing=routing)["shards"][0][0]["shard"]
                routed[shard] = routing
                if len(routed) == 2:
                    break
            assert len(routed) == 2
            extra = [(f"extra-{i}-{shard}", "甲", "2026-01-02", f"g{shard}-{i}", "202601")
                     for shard in routed for i in range(65)]
            route_by_ref = {r[0]: routed[int(r[0].rsplit("-", 1)[-1])] for r in extra}
            bulk(es, ({"_index": name, "_id": row[0], "_routing": route_by_ref[row[0]],
                       "_source": dict(zip(TYPES, row))} for row in extra), refresh=True)
            result = run(remote, path, [GROUP], es=es)["month_groups"]["buckets"][0]["by_group"]
            assert result["doc_count_error_upper_bound"] > 0 and result["sum_other_doc_count"] > 0
            write_csv(src, [*ROWS, *extra])
            dataset.import_local(path, data, src, replace=True)
            with pytest.raises(RuntimeError, match="分片近似"):
                run(limited(data), path, [GROUP])
        finally:
            es.indices.delete(index=name)
