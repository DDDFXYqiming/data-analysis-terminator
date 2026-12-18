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
from terminator.analysis.metrics.standalone.classification_matrix import Module
from terminator.analysis.portable.legacy import LOCAL_ADAPTERS
from terminator.config.schema import MetricDefinition
from terminator.data import dataset
from terminator.data.query_scope import query_context

TYPES = {"ref": "keyword", "region": "keyword", "at": "date", "branch": "keyword", "topic": "keyword",
         "detail": "keyword"}
ROWS = [
    ("01", "甲", "2026-01-01", "A", "X", "仅合成的样本一"),
    ("02", "甲", "2026-01-05", "A", "X", "仅合成的样本二"),
    ("03", "甲", "2026-01-31", "A", "Y", "仅合成的样本三"),
    ("04", "甲", "2026-01-31", "A", None, "仅合成的样本四"),
    ("05", "甲", "2026-02-01", "B", "X", "仅合成的样本五"),
    ("06", "甲", "2026-02-01", "B", "Z", "仅合成的样本六"),
    ("07", "甲", "2026-02-28", "C", None, "仅合成的样本七"),
    ("08", "甲", "2026-02-28", None, "X", "仅合成的样本八"),
    ("09", "乙", "2026-02-28", "越界", "Z", "不可进入甲范围"),
]
MATRIX = {"id": "matrix", "module": "classification_matrix", "scope": "all",
          "outer_field": "branch", "inner_field": "topic", "outer_size": 4, "inner_size": 3,
          "all_outer": ["A", "B", "C", "D"], "all_inner": ["X", "Y", "Z"], "hit_fields": ["detail"], "hit_size": 3}


def config(**overrides):
    return {"adapter": "field_pool", "field_types": TYPES, "required_fields": list(TYPES), "date_field": "at",
            "identity_fields": ["ref"], **overrides}


def write_csv(path):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(TYPES)
        w.writerows(ROWS)


@pytest.fixture
def local(tmp_path):
    path = tmp_path / "profiles" / "matrix"
    path.mkdir(parents=True)
    data = config(engine="duckdb", dataset_id=dataset.new_id())
    src = tmp_path / "matrix.csv"
    write_csv(src)
    dataset.import_local(path, data, src, replace=True)
    return path, data


def limited(data):
    return {**data, "row_filters": [{"field": "region", "op": "eq", "value": "甲"}]}


def defn(metric):
    return MetricDefinition(id=metric["id"], module=metric["module"],
                            params={k: v for k, v in metric.items() if k not in ("id", "module")})


def run(data, path, metric=MATRIX, es=None, start=None, end=None):
    context = {**query_context(start, end, data, ""), "data_profile": data, "profile_path": str(path)}
    return execute_metrics(es, (metric["id"],), [metric], context)[metric["id"]]


def test_actual_count_templates_use_only_two_dimensions_and_no_detail_projection():
    root = Path(__file__).resolve().parents[1] / "profiles"
    for profile in ("mock_library", "mock_cafe", "mock_gameops"):
        path = root / profile
        data = yaml.safe_load((path / "data.yaml").read_text(encoding="utf-8"))
        metrics = yaml.safe_load((path / "metrics.yaml").read_text(encoding="utf-8"))["metrics"]
        metric = next(m for m in metrics if m["module"] == "classification_matrix")
        adapter = LOCAL_ADAPTERS["classification_matrix"]
        plan = adapter.plan(adapter.prepare(defn(metric), {"data_profile": data}))
        assert metric.get("agreement", False) is False and metric["hit_fields"]
        assert plan.fields() == {metric["outer_field"], metric["inner_field"]}
        render = yaml.safe_load((path / "render.yaml").read_text(encoding="utf-8"))
        blocks = [block for sec in render["content_templates"]["sections"].values() for block in sec.get("blocks", [])
                  if block.get("metric") == metric["id"]]
        assert blocks and all(b.get("rows") == "rows" for b in blocks)


def test_independent_denominators_explicit_zero_and_missing_scope(local):
    path, data = local
    result = run(limited(data), path)
    assert result["total"] == 8
    assert result["outer_rows"] == [
        {"outer": "A", "count": 4, "share_pct": 50.0, "inner_count": 2},
        {"outer": "B", "count": 2, "share_pct": 25.0, "inner_count": 2},
        {"outer": "C", "count": 1, "share_pct": 12.5, "inner_count": 0},
    ]
    assert result["rows"][0] == {"outer": "A", "inner": "X", "count": 2, "share_pct": 50.0,
                                 "outer_share_pct": 50.0, "global_share_pct": 25.0, "inner_share_pct": 66.67}
    assert [(r["outer"], r["inner"]) for r in result["rows"]] == [("A", "X"), ("A", "Y"), ("B", "X"), ("B", "Z")]
    assert result["zero_count"] == 8 and len(result["matrix_rows"]) == 12
    assert {"outer": "D", "inner": "X", "count": 0} in result["zero_rows"]
    assert all(r["inner"] is not None for r in result["matrix_rows"])
    observed = run(limited(data), path, {**MATRIX, "outer_scope": "present"})
    assert {r["outer"] for r in observed["matrix_rows"]} == {"A", "B", "C"}
    assert "records" not in result and "hit_fields" not in result


@pytest.mark.parametrize("extra", [
    {"agreement": True}, {"content_field": "detail"}, {"hit_fields": ["detail", "ref"]},
    {"hit_fields": ["*"]}, {"sub_agg": {"type": "raw"}}, {"all_inner": ["X", "X"]},
])
def test_rejects_detail_or_invalid_axes(local, extra):
    path, data = local
    with pytest.raises(ValueError):
        run(limited(data), path, {**MATRIX, **extra})


def test_refuses_to_turn_truncation_into_fixed_zeros(local):
    path, data = local
    for limit, label in (("outer_size", "父"), ("inner_size", "子")):
        with pytest.raises(RuntimeError, match=label + "分组超过完整"):
            run(limited(data), path, {**MATRIX, limit: 1})


def test_real_two_shards_preserve_counts_and_native_hit_contract(local):
    url = os.getenv("DAT_DUAL665_TEST_ES")
    if not url:
        pytest.skip("Requires a disposable isolated Elasticsearch 8.x")
    with Elasticsearch(url) as es:
        assert es.info()["cluster_name"] == "dat-b-665-isolated"
        name = "dat-b-665-matrix-" + uuid4().hex
        path, data = local
        mapping = {"properties": {key: {"type": kind} for key, kind in TYPES.items()}}
        es.indices.create(index=name, settings={"number_of_shards": 2, "number_of_replicas": 0}, mappings=mapping)
        alias = name + "-scope"
        try:
            es.indices.put_alias(index=name, name=alias, filter={"term": {"region": "甲"}})
            remote = config(engine="elasticsearch", es_index=alias)
            bulk(es, ({"_index": name, "_id": row[0], "_source": dict(zip(TYPES, row))} for row in ROWS), refresh=True)
            module = Module()
            with_hits = defn(MATRIX)
            plain = defn({k: v for k, v in MATRIX.items() if k not in ("hit_fields", "hit_size")})
            context = {**query_context(None, None, remote, ""), "data_profile": remote}
            native_hits = es.search(index=alias, body=module.build_query(with_hits, context))
            native_plain = es.search(index=alias, body=module.build_query(plain, context))
            hit_leaf = native_hits["aggregations"]["matrix"]["buckets"][0]["matrix_inner"]["buckets"][0]
            assert hit_leaf["docs"]["hits"]["hits"][0]["_source"]["detail"].startswith("仅合成")
            assert module.normalize(with_hits, native_hits, context) == module.normalize(plain, native_plain, context)
            assert run(remote, path, es=es) == run(limited(data), path)
            for window in (("2026-02-01", "2026-02-28"), ("2026-03-01", "2026-03-31")):
                args = {"start": window[0], "end": window[1]}
                metric = {**MATRIX, "scope": "current", "outer_scope": "present"}
                assert run(remote, path, metric, es=es, **args) == run(limited(data), path, metric, **args)
            requesting_detail = {**MATRIX, "agreement": True, "content_field": "detail"}
            assert run(remote, path, requesting_detail, es=es)["records"]
            with pytest.raises(ValueError, match="一致性审查"):
                run(limited(data), path, requesting_detail)
        finally:
            es.indices.delete(index=name)
