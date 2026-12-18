from __future__ import annotations

import csv
import os
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk
from fastapi.testclient import TestClient

from terminator.analysis.metrics._registry import get_metric_modules
from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.portable.runtime import LOCAL_ADAPTERS
from terminator.api.app import app
from terminator.data import dataset
from terminator.data.query_scope import query_context

TYPES = {"line": "string", "ticket": "string", "state": "keyword", "at": "date", "amount": "integer"}
ROWS = [
    ("1", "001", "甲", "2026-01-01", 10),
    ("2", "001", "甲", "2026-01-31", 20),
    ("3", "002", "乙", "2026-01-02", 0),
    ("4", "003", "乙", "2026-01-03", None),
    ("5", "004", None, "2026-01-15", 20),
    ("6", "005", "丙", "2026-02-01", 100),
    ("7", "006", "乙", "2026-02-02", 200),
]
METRICS = [
    {"id": "count", "module": "count_total"},
    {"id": "present", "module": "filter_count", "field": "amount", "operator": "exists"},
    {"id": "missing", "module": "filter_count", "field": "amount"},
    {"id": "term", "module": "filter_count", "field": "state", "operator": "term", "value": "乙"},
    {"id": "range_amount", "module": "filter_count", "field": "amount", "operator": "range", "range": {"gte": 10, "lt": 25}},
    {"id": "ranking", "module": "terms_distribution", "field": "state", "size": 1, "anomaly_flag": {"high_share": 35}},
]


def write_rows(path, rows=ROWS):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(TYPES)
        writer.writerows(rows)


@pytest.fixture
def local_rows(tmp_path):
    root = tmp_path / "profiles" / "legacy"
    root.mkdir(parents=True)
    data = {"engine": "duckdb", "adapter": "field_pool", "dataset_id": dataset.new_id(),
            "date_field": "at", "field_types": TYPES, "required_fields": list(TYPES), "identity_fields": ["line"]}
    file = tmp_path / "rows.csv"
    write_rows(file)
    assert dataset.import_local(root, data, file, replace=True)["success"] == 7
    return root, data


def compute(data, *, root=None, es=None, start="2026-01-01", end="2026-01-31", metrics=METRICS, **overrides):
    ctx = {**query_context(start, end, data, ""), "data_profile": data, "preview_metric_id": "ranking", **overrides}
    if root is not None:
        ctx["profile_path"] = str(root)
    return execute_metrics(es, tuple(m["id"] for m in metrics), metrics, ctx)


def test_catalog_engine_contract_identifies_all_registered_entries():
    response = TestClient(app).get("/api/modules")
    assert response.status_code == 200
    mods = {m["name"]: m for m in response.json()["modules"]}
    assert mods.keys() == get_metric_modules().keys()
    assert set(LOCAL_ADAPTERS) <= mods.keys()
    assert {name for name, m in mods.items() if m["engine_support"]["duckdb"]["state"] == "conditional"} == set(LOCAL_ADAPTERS)
    assert all(set(m["engine_support"]) == {"duckdb", "elasticsearch"} for m in mods.values())
    assert mods["lookup_reconcile"]["engine_support"]["elasticsearch"]["state"] == "unavailable"
    assert mods["period_decomposition"]["engine_support"]["duckdb"]["state"] == "needs_binding"
    assert mods["date_histogram_nested"]["engine_support"]["duckdb"]["alternative"] is None


def _january(results):
    assert results["count"]["total"] == 5
    assert [results[k]["doc_count"] for k in ("present", "missing", "term", "range_amount")] == [4, 1, 2, 3]
    assert [results[k]["share_pct"] for k in ("present", "missing", "term", "range_amount")] == [80.0, 20.0, 40.0, 60.0]
    rank = results["ranking"]
    assert rank["total"] == 5 and rank["items"] == [{"key": "乙", "count": 2, "share_pct": 40.0}]
    assert rank["buckets"] == [{"key": "乙", "doc_count": 2}]
    assert rank["_preview_coverage"] == {"other": 2, "error": 0}
    assert rank["rows"][0]["anomaly"] == "占比超过35.0%"


def test_local_legacy_shapes_period_and_empty(local_rows):
    root, data = local_rows
    _january(compute(data, root=root))
    empty = compute(data, root=root, start="2026-04-01", end="2026-04-30")
    assert empty["count"]["total"] == 0 and empty["ranking"]["items"] == []
    assert empty["term"] == {"id": "term", "doc_count": 0, "value": 0}
    feb = compute(data, root=root, start="2026-02-01", end="2026-02-28")
    assert feb["count"]["total"] == 2 and feb["range_amount"]["doc_count"] == 0


def test_local_legacy_keeps_authorized_row_scope_and_rejects_unknown_query(local_rows):
    root, data = local_rows
    data = {**data, "row_filters": [{"field": "state", "op": "eq", "value": "乙"}]}
    jan = compute(data, root=root)
    assert jan["count"]["total"] == 2 and jan["missing"]["share_pct"] == 50.0
    all_time = compute(data, root=root, metrics=[{**METRICS[0], "scope": "all"}])
    assert all_time["count"]["total"] == 3
    for changes, msg in [
        ({"base_filter": {"match_all": {}}}, "原生 ES"),
        ({"exclude": ["甲"]}, "排除值"),
        ({"field": "at"}, "单值文本或整数"),
        ({"query": {"match_all": {}}}, "原生筛选"),
    ]:
        with pytest.raises(ValueError, match=msg):
            compute(data, root=root, metrics=[{**METRICS[-1], **changes}])
    with pytest.raises(ValueError, match="不支持附加 ES DSL"):
        compute(data, root=root, query={"match_all": {}})
    with pytest.raises(ValueError, match="gt/gte/lt/lte"):
        compute(data, root=root, metrics=[{**METRICS[-2], "range": {"format": "yyyy"}}])


def test_real_es_and_duckdb_legacy_values(local_rows):
    url = os.getenv("DAT_DUAL665_TEST_ES")
    if not url:
        pytest.skip("Set DAT_DUAL665_TEST_ES to an isolated, disposable ES endpoint")
    es = Elasticsearch(url)
    assert es.info()["cluster_name"] == "dat-b-665-isolated"
    idx = "dat-b-665-" + uuid4().hex
    mapping = {k: {"type": {"string": "keyword", "integer": "long"}.get(v, v)} for k, v in TYPES.items()}
    es.indices.create(index=idx, settings={"number_of_shards": 1, "number_of_replicas": 0}, mappings={"properties": mapping})
    try:
        bulk(es, ({"_index": idx, "_id": row[0], "_source": {k: v for k, v in zip(TYPES, row) if v is not None}} for row in ROWS),
             refresh=True)
        root, local_cfg = local_rows
        es_cfg = {"engine": "elasticsearch", "adapter": "field_pool", "es_index": idx, "date_field": "at", "field_types": TYPES}
        for start, end in (("2026-01-01", "2026-01-31"), ("2026-02-01", "2026-02-28"), ("2026-04-01", "2026-04-30")):
            remote = compute(es_cfg, es=es, start=start, end=end)
            local = compute(local_cfg, root=root, start=start, end=end)
            for k, result in remote.items():
                expected = {key: val for key, val in result.items() if key != "_province_scope"}
                assert local[k] == expected, (start, k, local[k], expected)
            if start.startswith("2026-01"):
                _january(remote)
        native = compute(es_cfg, es=es, metrics=[{**METRICS[-1], "base_filter": {"term": {"state": "甲"}}}])
        assert native["ranking"]["items"] == [{"key": "甲", "count": 2, "share_pct": 100.0}]
    finally:
        es.indices.delete(index=idx)
        es.close()
