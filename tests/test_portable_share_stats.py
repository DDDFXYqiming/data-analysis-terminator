from __future__ import annotations

import csv
import os
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk

from terminator.analysis.metrics.execution import execute_metrics
from terminator.api.modules import module_schema
from terminator.data import dataset

TYPES = {"id": "string", "region": "string", "topic": "string", "value": "number"}
ROWS = [
    ("a", "甲", "有效", 0), ("b", "甲", None, 5.5),
    ("c", "乙", "未分类", 1.25), ("d", None, "有效", None),
    ("e", "未分类", "有效", 10), ("f", "乙", "有效", 10000.01),
    ("g", "甲", "有效", -0.5), ("h", "乙", "有效", 10.1254),
]
SHARE = {"id": "share", "module": "filtered_share", "field": "region", "hit_field": "topic", "size": 2,
         "exclude": ["未分类"]}
STATS = {"id": "s", "module": "stats_range", "field": "value", "ranges": [
    {"key": "负", "to": 0}, {"key": "中", "from": 0, "to": 10}, {"key": "高", "from": 10},
]}
# Explicitly different module for analysis/reconciliation. This is never an
# automatic substitution for stats_range or for decisions using its raw double.
AGG = {"id": "study", "module": "aggregate", "measures": [
    {"key": "sum", "field": "value", "op": "sum", "precision": 8},
    {"key": "count", "field": "value", "op": "count"},
]}


def _config(**kw):
    return {"adapter": "field_pool", "field_types": TYPES, "required_fields": list(TYPES), "identity_fields": ["id"], **kw}


@pytest.fixture
def local_metrics(tmp_path):
    root = tmp_path / "share_stats"
    root.mkdir()
    data = _config(engine="duckdb", dataset_id=dataset.new_id())
    src = tmp_path / "records.csv"
    with src.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(TYPES)
        writer.writerows(ROWS)
    dataset.import_local(root, data, src, replace=True)
    return root, data


def run(data, *metrics, path=None, es=None):
    ids = tuple(m["id"] for m in metrics)
    return execute_metrics(es, ids, list(metrics), {"profile_path": str(path), "data_profile": data,
                                                    "es_index": data.get("es_index", "")})


def check(share):
    assert (share["total"], share["hit_total"], share["hit_share_pct"]) == (8, 6, 75.0)
    assert share["rows"] == [{"key": k, "count": 3, "share_all_pct": 37.5, "share_hit_pct": 50.0} for k in ("乙", "甲")]


def test_local_full_denominator_and_empty(local_metrics):
    path, data = local_metrics
    baseline = run(data, SHARE, path=path)["share"]
    check(baseline)
    # Field used for grouping can be null or excluded even when the separate
    # hit field contributed. Applying an output limit cannot alter the denominators.
    one = run(data, {**SHARE, "size": 1}, path=path)["share"]
    assert len(one["rows"]) == 1 and one["hit_total"] == 6
    inherited = {k: v for k, v in SHARE.items() if k != "exclude"}
    assert run({**data, "theme_fallbacks": ["未分类"]}, inherited, path=path)["share"] == baseline
    filtered = run({**data, "row_filters": [{"field": "region", "op": "eq", "value": "甲"}]}, SHARE, path=path)["share"]
    assert (filtered["total"], filtered["hit_total"]) == (3, 2)
    empty = run({**data, "row_filters": [{"field": "region", "op": "eq", "value": "不存在"}]}, SHARE, path=path)["share"]
    assert empty == {"id": "share", "rows": [], "total": 0, "hit_total": 0, "hit_share_pct": 0}
    with pytest.raises(ValueError, match="单值文本"):
        run(data, {**SHARE, "hit_field": "value"}, path=path)
    with pytest.raises(ValueError, match="最多支持 15"):
        run(data, {**SHARE, "exclude": [str(i) for i in range(16)]}, path=path)


def test_stats_range_boundary_is_disclosed_and_legacy_alias_is_blocked_locally(local_metrics):
    path, data = local_metrics
    states = module_schema("stats_range")["engine_support"]
    assert states["elasticsearch"]["state"] == "direct"
    assert states["duckdb"]["state"] == "unavailable" and "贴线阈值" in states["duckdb"]["reason"]
    with pytest.raises(ValueError, match="贴线阈值"):
        run(data, STATS, path=path)


def test_real_es_share_and_numeric_threshold_boundary(local_metrics):
    url = os.getenv("DAT_DUAL665_TEST_ES")
    if not url:
        pytest.skip("Set DAT_DUAL665_TEST_ES to an isolated, disposable ES endpoint")
    idx = "dat-b-665-share-" + uuid4().hex
    es = Elasticsearch(url)
    info = es.info()
    assert info["cluster_name"] == "dat-b-665-isolated"
    es.indices.create(index=idx, settings={"number_of_shards": 1, "number_of_replicas": 0},
                      mappings={"properties": {k: {"type": "double" if v == "number" else "keyword"} for k, v in TYPES.items()}})
    try:
        bulk(es, ({"_index": idx, "_id": row[0], "_source": {k: v for k, v in zip(TYPES, row) if v is not None}} for row in ROWS),
             refresh=True)
        local = run(local_metrics[1], SHARE, AGG, path=local_metrics[0])
        native = run(_config(engine="elasticsearch", es_index=idx), SHARE, STATS, es=es)
        check(local["share"])
        assert local["share"] == native["share"]
        old = native["s"]["stats"]
        current = local["study"]["items"][0]
        assert old["count"] == current["count"] == 7
        assert [b["doc_count"] for b in native["s"]["buckets"]] == [1, 3, 3]
        assert current["sum"] == pytest.approx(old["sum"], rel=0, abs=1e-8)  # only this fixture
        if info["version"]["number"] == "8.17.4":
            # Being numerically close does not make a business verdict equal.
            # Native sums on this fixed single shard retain the final double bit.
            edge = 10026.385400000001
            assert old["sum"] >= edge and current["sum"] < edge
    finally:
        es.indices.delete(index=idx)
        es.close()
