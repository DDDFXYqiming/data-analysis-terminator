from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.portable import AnalysisSpec
from terminator.analysis.portable.elasticsearch import ElasticAnalysis
from terminator.analysis.portable.query import bind
from terminator.data import dataset
from terminator.data.es_client import IncompleteSearch


@pytest.fixture
def local_dataset(tmp_path):
    root = tmp_path / "profiles" / "shop"
    root.mkdir(parents=True)
    types = dict(line="string", order_id="string", store="string", at="datetime", status="string", amount="number")
    data = {
        "adapter": "field_pool", "engine": "duckdb", "dataset_id": dataset.new_id(),
        "required_fields": list(types), "field_types": types, "timezone": "+08:00", "date_field": "at",
        "identity_fields": ["line"], "row_filters": [{"field": "status", "op": "eq", "value": "paid"}],
    }

    def write(rows, version=None, reset=False):
        file = tmp_path / "records.csv"
        file.write_text(",".join(types) + "\n" + rows, encoding="utf-8")
        return dataset.import_local(root, data, file, replace=reset, expected=version)["dataset"]

    write("a,001,甲,2026-01-31T15:59:59Z,paid,0.10\n"
          "b,001,甲,2026-01-01T00:00:00+08:00,paid,0.20\n"
          "c,002,乙,2026/1/5,paid,0\n"
          "d,003,乙,2026-01-05,cancel,999\n")
    return root, data, write


def run(root, data, metrics, **overrides):
    context = {"data_profile": data, "profile_path": str(root), **overrides}
    return execute_metrics(None, (metrics[-1]["id"],), metrics, context)[metrics[-1]["id"]]


def measure(**attributes):
    return {
        "id": "sales", "module": "aggregate",
        "measures": [
            {"key": "count", "op": "count"},
            {"key": "valid", "op": "count", "field": "amount"},
            {"key": "sum", "op": "sum", "field": "amount", "unit": "元"},
            {"key": "avg", "op": "avg", "field": "amount"},
            {"key": "orders", "op": "distinct", "field": "order_id"},
        ], **attributes,
    }


def test_atomic_append_scope_and_fresh_reads(local_dataset):
    root, data, write = local_dataset
    first = dataset.current(root, data)
    assert first.rows == 4
    next_month = "e,004,乙,2026-01-31T16:00:00Z,paid,2.01\nf,4,丙,2026-2-3,paid,\n"
    assert write(next_month, 1)["rowCount"] == 6
    for rows, reason in [(next_month, "重复"), ("g,008,甲,2026-02-03,paid,abc", "第 2 行")]:
        with pytest.raises(ValueError, match=reason):
            write(rows, 2)
    with pytest.raises(ValueError, match="版本已变化"):
        write(next_month, 1, True)
    with dataset._writer(dataset.directory(root, data)):
        with pytest.raises(ValueError, match="正在更新"):
            write(next_month, 2)
        assert dataset.current(root, data).version == 2
    assert len(list(first.path.parent.glob("*.duckdb"))) == 2
    other = root.with_name("reader")
    other.mkdir()
    assert dataset.current(other, data).version == 2
    with pytest.raises(ValueError, match="只读"):
        dataset.import_local(other, data, root.parent.parent / "records.csv", replace=True)
    assert run(root, data, [measure()], snapshot=first)["total"] == 3
    result = run(root, data, [measure()])
    assert result["items"] == [{"count": 5, "valid": 4, "sum": 2.31, "avg": 0.58, "orders": 4}]
    assert result["version"] == 2 and result["sampleCounts"] == {"avg": [4], "sum": [4]}
    assert result["complete"] and not result["approximate"]
    assert result["units"]["sum"] == "元"
    month = measure(dimensions=[{"key": "month", "field": "at", "grain": "month"}])
    assert [item["orders"] for item in run(root, data, [month])["items"]] == [2, 2]
    feb = run(root, data, [month], start_date="2026-02-01", end_date="2026-02-01")
    assert feb["total"] == 1 and feb["items"][0]["sum"] == 2.01
    empty = run(root, data, [measure(filters=[{"field": "store", "op": "eq", "value": "' OR TRUE --"}])])
    assert empty["items"] == [{"count": 0, "valid": 0, "sum": None, "avg": None, "orders": 0}]
    nil = run(root, data, [measure(filters=[{"field": "amount", "op": "is_null"}])])
    assert nil["items"] == [{"count": 1, "valid": 0, "sum": None, "avg": None, "orders": 1}]
    assert write(next_month, 2, True)["rowCount"] == 2
    assert run(root, data, [measure()], snapshot=first)["version"] == 1


def test_derivation_requires_exact_compatible_inputs(local_dataset, monkeypatch):
    from terminator.analysis.portable import duckdb

    root, data, write = local_dataset
    write("e,A,乙,2026-02-02,paid,5")
    calls = []
    execute = duckdb.execute

    connections = []

    def record(query, mid, snap, *, connection):
        calls.append(mid)
        connections.append(connection)
        return execute(query, mid, snap, connection=connection)

    monkeypatch.setattr(duckdb, "execute", record)
    group = [{"key": "group", "field": "store"}]
    first = measure(id="jan", dimensions=group, period={"field": "at", "end": "2026-02-01"})
    second = measure(id="feb", dimensions=group, period={"field": "at", "start": "2026-02-01"})
    change = {"id": "change", "module": "period_decomposition", "inputs": {"before": "jan", "after": "feb"}}
    result = run(root, data, [first, second, change])
    assert calls == ["jan", "feb"]
    assert connections[0] is connections[1] and connections[0] is not None
    assert (result["before_total"], result["after_total"], result["delta_total"]) == (3, 1, -2)
    for bad, reason in [({"limit": 1}, "截断"), ({"dimensions": []}, "分组粒度"),
                        ({"measures": [{"key": "count", "op": "distinct", "field": "order_id"}]}, "计算方式")]:
        with pytest.raises(RuntimeError, match=reason):
            run(root, data, [{**first, **bad}, second, change])
    with pytest.raises(ValueError, match="需要 Elasticsearch"):
        run(root, data, [{"module": "date_histogram_nested", "id": "old"}])
    with pytest.raises(ValueError, match="当前数据集"):
        run(root, data, [measure()], snapshot=replace(dataset.current(root, data), dataset=dataset.new_id()))
    for bad in [{"dataset": "arbitrary"}, {"query": {"match_all": {}}}, {"scope": "all"},
                {"dimensions": [{"key": "x", "field": "hidden"}]}, {"sql": "select 1"}]:
        with pytest.raises(ValueError):
            run(root, data, [measure(**bad)])


@pytest.mark.parametrize("problem", ["timeout", "shards", "missing", "duplicate", "inexact"])
def test_incomplete_es_pages_are_not_results(problem):
    raw = {"field_types": {"store": "keyword"}}
    query = bind(AnalysisSpec.model_validate({
        "dimensions": [{"key": "shop", "field": "store"}], "measures": [{"key": "count", "op": "count"}],
    }), {"data_profile": raw})
    seen = []
    closed = []

    def search(**kwargs):
        assert not kwargs["allow_partial_search_results"]
        seen.append(kwargs["body"])
        base = {"hits": {"total": {"value": 2, "relation": "eq"}}}
        if len(seen) == 1:
            return {**base, "aggregations": {"n0": {"doc_count": 2}, "v0": {"value": 2}, "ignored": {"doc_count": 0}}}
        if len(seen) == 2:
            return {**base, "pit_id": "second", "aggregations": {"groups": {
                "buckets": [{"key": {"d0": "A"}, "doc_count": 1}], "after_key": {"d0": "A"}}}}
        assert len(seen) == 3 and seen[-1]["pit"]["id"] == "second"
        return {**base, **{
            "timeout": {"timed_out": True}, "shards": {"_shards": {"failed": 1}},
            "missing": {"aggregations": {"groups": {"buckets": []}}},
            "duplicate": {"aggregations": {"groups": {"buckets": [{"key": {"d0": "A"}, "doc_count": 1}]}}},
            "inexact": {"hits": {"total": {"value": 2, "relation": "gte"}}},
        }[problem]}

    mapping = {"idx": {"mappings": {"properties": {"store": {"type": "keyword"}}}}}
    client = SimpleNamespace(search=search, indices=SimpleNamespace(get_mapping=lambda **kw: mapping),
                             open_point_in_time=lambda **kw: {"id": "first"},
                             close_point_in_time=lambda id: closed.append(id))
    with pytest.raises(IncompleteSearch), ElasticAnalysis(client, "idx") as engine:
        engine.execute(query, "by_store")
    assert closed == ["second"]


def test_append_merges_only_new_rows_before_sort_rounding_and_limit(local_dataset, monkeypatch):
    from terminator.analysis.portable import duckdb

    root, data, write = local_dataset
    base = measure(dimensions=[{"field": "store", "key": "store"}], limit=1,
                   sort=[{"key": "sum", "order": "desc"}])
    base["measures"].pop()
    statement = duckdb._statement
    offsets = []

    def capture(*args, **kwargs):
        offsets.append(kwargs.get("offset", 0))
        return statement(*args, **kwargs)

    monkeypatch.setattr(duckdb, "_statement", capture)
    initial = run(root, data, [base])
    assert initial["items"][0]["store"] == "甲"
    write("g,007,乙,2026-03-01,paid,11.11\nh,008,乙,2026-03-01,paid,\ni,009,甲,2026-03-01,cancel,88", 1)
    delta = run(root, data, [base])
    assert offsets[-1] == 4
    assert delta["items"] == [{"store": "乙", "count": 3, "valid": 2, "sum": 11.11, "avg": 5.56}]
    assert delta["total"] == 5 and delta["version"] == 2 and delta["groups"] == 2
    duckdb._partials.clear()
    assert run(root, data, [base]) == delta
    assert offsets[-1] == 0
    other = {**data, "row_filters": []}
    write("j,010,甲,2026-03-01,paid,10", 2)
    assert run(root, other, [base])["total"] == 8
    assert offsets[-1] == 0
    write("k,011,乙,2026-03-01,paid,0.01", 3, True)
    assert run(root, other, [base])["total"] == 1
    assert offsets[-1] == 0


def test_distinct_across_appends_is_recomputed(local_dataset, monkeypatch):
    from terminator.analysis.portable import duckdb

    root, data, write = local_dataset
    metric = measure(measures=[{"key": "orders", "op": "distinct", "field": "order_id"}])

    def refuse_partial(*args, **kwargs):
        pytest.fail("跨批去重不能相加")

    monkeypatch.setattr(duckdb, "_partial_rows", refuse_partial)
    assert run(root, data, [metric])["items"] == [{"orders": 2}]
    write("e,001,甲,2026-03-01,paid,1.23\nf,005,丙,2026-03-01,paid,2.34", 1)
    assert run(root, data, [metric])["items"] == [{"orders": 3}]
