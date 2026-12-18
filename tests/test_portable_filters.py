from __future__ import annotations

import csv
import os
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk

from terminator.analysis.metrics.execution import execute_metrics
from terminator.data import dataset
from terminator.data.query_scope import query_context

TYPES = {"line": "keyword", "region": "keyword", "state": "keyword", "at": "date",
         "items": "integer", "price": "number", "verified": "boolean", "description": "string"}
ROWS = [
    ("01", "甲", "已办", "2026-01-01", 0, 0, True, "blue sky"),
    ("02", "甲", "待核", "2026-02-01", None, None, False, "blue sky"),
    ("03", "甲", "待核", "2026-02-15", 10, 10, True, "blue sky"),
    ("04", "乙", None, "2026-02-15", 20, 20, False, "blue sky"),
    ("05", "乙", "已办", "2026-03-01", 9, 9.9, True, "blue sky"),
    ("06", "乙", None, "2026-03-01", 10, 10, None, "blue sky"),
]
GROUPS = [
    ("全量", {"match_all": {}}),
    ("办理", {"terms": {"state": ["已办", "待核"]}}),
    ("缺状态", {"bool": {"must_not": {"exists": {"field": "state"}}}}),
    ("二月底以前中值", {"bool": {"filter": [
        {"range": {"items": {"gte": 9, "lt": 10}}}, {"range": {"at": {"lt": "2026-03-01"}}},
    ]}}),
    ("九到十", {"range": {"items": {"gte": 9, "lt": 10}}}),
    ("甲且金额齐", {"bool": {"filter": [
        {"term": {"region": "甲"}}, {"exists": {"field": "price"}},
    ]}}),
    ("未经核实", {"term": {"verified": False}}),
]
FILTER = {"id": "groups", "module": "filters", "filters": [{"name": name, "filter": q} for name, q in GROUPS]}


def config(**override):
    return {"adapter": "field_pool", "field_types": TYPES, "required_fields": list(TYPES),
            "identity_fields": ["line"], "date_field": "at", **override}


def write_rows(path):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(TYPES)
        writer.writerows(ROWS)


def es_rows():
    for i, row in enumerate(ROWS):
        doc = dict(zip(TYPES, row))
        # Keep one explicit JSON null and one omitted field under ordinary ES mapping.
        if i == 5:
            del doc["state"]
        yield doc


@pytest.fixture
def local(tmp_path):
    profile = tmp_path / "profiles" / "groups"
    profile.mkdir(parents=True)
    data = config(engine="duckdb", dataset_id=dataset.new_id())
    csv_file = tmp_path / "rows.csv"
    write_rows(csv_file)
    dataset.import_local(profile, data, csv_file, replace=True)
    return profile, data


def compute(data, *, path, es=None, start=None, end=None, metric=FILTER):
    context = {**query_context(start, end, data, ""), "data_profile": data, "profile_path": str(path)}
    return execute_metrics(es, (metric["id"],), [metric], context)[metric["id"]]


def counts(result):
    return [result[name]["doc_count"] for name, _ in GROUPS]


def test_local_nonexclusive_groups_and_authorized_scope(local):
    path, data = local
    actual = compute(data, path=path)
    assert actual["total"] == 6 and counts(actual) == [6, 4, 2, 0, 1, 2, 2]
    assert actual["缺状态"] == {"doc_count": 2, "share_pct": 33.33}
    assert compute(data, path=path, start="2026-02-01", end="2026-02-28")["total"] == 3
    limited = compute({**data, "row_filters": [{"field": "region", "op": "eq", "value": "甲"}]},
                      path=path, start="2026-02-01", end="2026-02-28", metric={**FILTER, "scope": "all"})
    assert limited["total"] == 3 and counts(limited) == [3, 3, 0, 0, 0, 2, 1]
    empty = compute(data, path=path, start="2026-04-01", end="2026-04-30")
    assert empty["total"] == 0 and counts(empty) == [0] * len(GROUPS)
    assert "share_pct" not in empty["全量"]


@pytest.mark.parametrize(("query", "match"), [
    ({"term": {"description": "blue"}}, "分析型文本"),
    ({"term": {"tags": "blue"}}, "多值"),
    ({"term": {"verified": 0}}, "字段类型 boolean"),
    ({"term": {"price": 9.9}}, "小数"),
    ({"range": {"price": {"gte": 0}}}, "小数边界"),
    ({"range": {"items": {"gt": 9, "gte": 8}}}, "各声明一个"),
    ({"range": {"at": {"gt": "now"}}}, "YYYY"),
    ({"range": {"at": {"gte": "2026-01-01", "format": "yyyy-MM-dd"}}}, "筛选"),
    ({"bool": {"should": [{"term": {"region": "甲"}}]}}, "筛选"),
    ({"term": {"region": ["甲", "乙"]}}, "筛选"),
])
def test_local_rejects_ambiguous_conditions(local, query, match):
    path, data = local
    data = {**data, "field_types": {**TYPES, "tags": "keyword[]"}}
    with pytest.raises(ValueError, match=match):
        compute(data, path=path, metric={**FILTER, "filters": [{"name": "例", "filter": query}]})


def test_local_does_not_open_other_raw_filters_or_ambiguous_names(local):
    path, data = local
    for metric in ({**FILTER, "query": {"match_all": {}}},
                   {"id": "groups", "module": "count_total", "filters": FILTER["filters"]}):
        with pytest.raises(ValueError, match="原生筛选"):
            compute(data, path=path, metric=metric)
    for names in (("同", "同"), ("total",), ("a.b",)):
        with pytest.raises(ValueError, match="名称"):
            compute(data, path=path, metric={**FILTER, "filters": [
                {"name": name, "filter": {"match_all": {}}} for name in names
            ]})


def test_native_es_and_real_local_match_and_keep_native_only_meanings(local):
    url = os.getenv("DAT_DUAL665_TEST_ES")
    if not url:
        pytest.skip("Set DAT_DUAL665_TEST_ES to an isolated, disposable ES endpoint")
    with Elasticsearch(url) as es:
        assert es.info()["cluster_name"] == "dat-b-665-isolated"
        idx = "dat-b-665-groups-" + uuid4().hex
        alias = idx + "-restricted"
        mapped = {"keyword": "keyword", "string": "text", "integer": "integer", "number": "double",
                  "boolean": "boolean", "date": "date"}
        es.indices.create(index=idx, settings={"number_of_shards": 1, "number_of_replicas": 0},
                          mappings={"properties": {**{k: {"type": mapped[v]} for k, v in TYPES.items()},
                                                   "tags": {"type": "keyword"}}})
        try:
            bulk(es, ({"_index": idx, "_id": doc["line"], "_source": {
                **doc, "tags": ["blue", "gold"] if i == 3 else ["gold"],
            }} for i, doc in enumerate(es_rows())), refresh=True)
            path, data = local
            remote = config(engine="elasticsearch", es_index=idx)
            for start, end in ((None, None), ("2026-02-01", "2026-02-28"), ("2026-04-01", "2026-04-30")):
                assert compute(remote, es=es, path=path, start=start, end=end) == compute(
                    data, path=path, start=start, end=end)
            es.indices.put_alias(index=idx, name=alias, filter={"term": {"region": "甲"}})
            local_limit = {**data, "row_filters": [{"field": "region", "op": "eq", "value": "甲"}]}
            all_periods = {**FILTER, "scope": "all"}
            assert compute({**remote, "es_index": alias}, es=es, path=path, metric=all_periods) == compute(
                local_limit, path=path, start="2026-02-01", end="2026-02-28", metric=all_periods)
            with pytest.raises(ValueError, match="行级"):
                compute({**remote, "row_filters": local_limit["row_filters"]}, es=es, path=path)
            native_only = {**FILTER, "filters": [
                {"name": "分析词", "filter": {"term": {"description": "blue"}}},
                {"name": "多标签", "filter": {"term": {"tags": "blue"}}},
            ]}
            native = compute(remote, es=es, path=path, metric=native_only)
            assert native["分析词"]["doc_count"] == 6 and native["多标签"]["doc_count"] == 1
            for group in native_only["filters"]:
                with pytest.raises(ValueError, match="分析型文本"):
                    compute({**data, "field_types": {**TYPES, "tags": "keyword[]"}}, path=path,
                            metric={**native_only, "filters": [group]})
        finally:
            es.indices.delete(index=idx)
