from __future__ import annotations

import csv
import os
from datetime import date
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk

from terminator.analysis.metrics.execution import execute_metrics
from terminator.data import dataset
from terminator.data.query_scope import query_context

TYPES = {"ref": "keyword", "area": "keyword", "at": "date", "tier": "integer", "verified": "boolean", "private": "string"}
DATA = [
    ("r3", "甲", "2026-01-10", 7, False, "不应投影"),
    ("r1", "甲", "2026-02-02", 7, True, "不应投影"),
    ("r9", "乙", "2026-12-31", 99, True, "不应进入甲的范围"),
    ("r2", "甲", None, 7, None, "不应投影"),
    ("r4", "甲", "2026-03-04", None, True, "不应投影"),
]
PERIOD = {"id": "date_range", "module": "date_range", "field": "at"}
DETAIL = {"id": "records", "module": "sample_records",
          "fields": ["ref", "at", "tier", "verified"], "sort": [{"tier": "desc"}, {"ref": {"order": "asc"}}], "size": 2}


def config(**overrides):
    return {"adapter": "field_pool", "field_types": TYPES, "required_fields": list(TYPES), "date_field": "at",
            "identity_fields": ["ref"], "field_roles": {k: "calculate" if k == "private" else "display" for k in TYPES},
            **overrides}


def write_csv(file, data=DATA):
    with file.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(TYPES)
        writer.writerows(data)


@pytest.fixture
def local(tmp_path):
    profile = tmp_path / "profiles" / "bounded"
    profile.mkdir(parents=True)
    data = config(engine="duckdb", dataset_id=dataset.new_id())
    file = tmp_path / "samples.csv"
    write_csv(file)
    dataset.import_local(profile, data, file, replace=True)
    return profile, data, file


def run(data, path, metrics=(PERIOD, DETAIL), es=None, start=None, end=None):
    context = {**query_context(start, end, data, ""), "data_profile": data, "profile_path": str(path)}
    return execute_metrics(es, tuple(m["id"] for m in metrics), list(metrics), context)


def restricted(data):
    return {**data, "row_filters": [{"field": "area", "op": "eq", "value": "甲"}]}


def test_local_scope_and_sorted_samples(local):
    path, data, _ = local
    got = run(restricted(data), path)
    assert got["date_range"]["period_min"]["value_as_string"].startswith("2026-01-10T")
    assert got["date_range"]["period_max"]["value_as_string"].startswith("2026-03-04T")
    assert got["records"] == {"id": "records", "total": 4, "shown": 2, "has_more": True, "rows": [
        {"ref": "r1", "at": "2026-02-02", "tier": 7, "verified": True},
        {"ref": "r2", "at": None, "tier": 7, "verified": None},
    ]}
    result = run(restricted(data), path, [{**DETAIL, "scope": "all"}], start="2026-02-01", end="2026-02-28")
    assert result["records"] == got["records"]


def test_prove_business_key_before_limit_and_only_inside_scope(local):
    path, data, file = local
    write_csv(file, [*DATA, ("r9", "乙", "2026-02-07", -1, False, "scope only")])
    dataset.import_local(path, {**data, "identity_fields": []}, file, replace=True)
    assert run(restricted(data), path)["records"]["total"] == 4
    with pytest.raises(RuntimeError, match="业务键存在重复或空值"):
        run(data, path, [{**DETAIL, "size": 1}])
    write_csv(file, [*DATA, (None, "甲", "2026-04-07", -1, False, "outside first page")])
    dataset.import_local(path, {**data, "identity_fields": []}, file, replace=True)
    with pytest.raises(RuntimeError, match="业务键存在重复或空值"):
        run(restricted(data), path, [{**DETAIL, "size": 1}])


@pytest.mark.parametrize(("metric", "msg"), [
    ({**PERIOD, "field": "timestamp"}, "纯日期"),
    ({**DETAIL, "sort": ["_doc"]}, "asc/desc"),
    ({**DETAIL, "sort": [{"tier": "desc"}]}, "单列业务键"),
    ({**DETAIL, "fields": ["ref", "tier", "private"]}, "仅用于计算"),
    ({**DETAIL, "fields": ["ref", "tier", "not_selected"]}, "标量字段"),
    ({**DETAIL, "sort": [{"tier": {"order": "desc", "missing": "_first"}}, {"ref": "asc"}]}, "指定 asc/desc"),
    ({**DETAIL, "filters": [{"match_all": {}}]}, "附加原生"),
])
def test_local_unsupported_domains_fail_before_read(local, metric, msg):
    path, data, _ = local
    with pytest.raises(ValueError, match=msg):
        run(data, path, [metric])


def test_actual_es_and_local_match_scope_null_endpoints_and_explicit_order(local):
    url = os.getenv("DAT_DUAL665_TEST_ES")
    if not url:
        pytest.skip("Requires an isolated Elasticsearch server")
    with Elasticsearch(url) as es:
        assert es.info()["cluster_name"] == "dat-b-665-isolated"
        idx = "dat-b-665-period-" + uuid4().hex
        alias = idx + "-restricted"
        es.indices.create(index=idx, settings={"number_of_shards": 1, "number_of_replicas": 0},
                          mappings={"properties": {k: {"type": "text" if v == "string" else v} for k, v in TYPES.items()}})
        try:
            bulk(es, ({"_index": idx, "_id": row[0], "_source": dict(zip(TYPES, row))} for row in DATA), refresh=True)
            es.indices.put_alias(index=idx, name=alias, filter={"term": {"area": "甲"}})
            path, data, _ = local
            remote = config(engine="elasticsearch", es_index=alias)
            for start, end in ((None, None), ("2026-02-01", "2026-02-28"), ("2026-08-01", "2026-08-31")):
                remote_result = run(remote, path, es=es, start=start, end=end)
                local_result = run(restricted(data), path, start=start, end=end)
                assert local_result == remote_result, (start, end, local_result, remote_result)
            extended = {**DETAIL, "size": 4}
            all_visible = run(remote, path, [extended], es=es)
            assert all_visible == run(restricted(data), path, [extended])
            assert [r["ref"] for r in all_visible["records"]["rows"]] == ["r1", "r2", "r3", "r4"]
            result = run(remote, path, es=es)
            value = result["date_range"]["period_min"]["value"]
            assert value == (date(2026, 1, 10) - date(1970, 1, 1)).days * 86400000
            assert run(remote, path, [{**DETAIL, "sort": ["_doc"]}], es=es)["records"]["shown"] == 2
        finally:
            es.indices.delete(index=idx)
