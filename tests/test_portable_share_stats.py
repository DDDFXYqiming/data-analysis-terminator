from __future__ import annotations

import csv
import os
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk

from terminator.analysis.metrics.execution import execute_metrics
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


def run(data, stats=STATS, share=SHARE, *, path=None, es=None):
    return execute_metrics(es, ("share", "s"), [share, stats], {"profile_path": str(path), "data_profile": data,
                                                              "es_index": data.get("es_index", "")})


def check(results):
    share = results["share"]
    assert (share["total"], share["hit_total"], share["hit_share_pct"]) == (8, 6, 75.0)
    assert share["rows"] == [{"key": k, "count": 3, "share_all_pct": 37.5, "share_hit_pct": 50.0} for k in ("乙", "甲")]
    stats = results["s"]
    assert [b["doc_count"] for b in stats["buckets"]] == [1, 3, 3]
    assert stats["stats"]["count"] == 7 and stats["stats"]["min"] == -.5 and stats["stats"]["max"] == 10000.01


def test_local_full_denominator_intervals_and_empty(local_metrics):
    path, data = local_metrics
    baseline = run(data, path=path)
    check(baseline)
    # Field used for grouping can be null or excluded even when the separate
    # hit field contributed. Applying an output limit cannot alter the denominators.
    one = run(data, share={**SHARE, "size": 1}, path=path)
    assert len(one["share"]["rows"]) == 1 and one["share"]["hit_total"] == 6
    inherited = {k: v for k,v in SHARE.items() if k != "exclude"}
    assert run({**data, "theme_fallbacks": ["未分类"]}, share=inherited, path=path)["share"] == baseline["share"]
    filtered = run({**data, "row_filters": [{"field": "region", "op": "eq", "value": "甲"}]}, path=path)
    assert (filtered["share"]["total"], filtered["share"]["hit_total"], filtered["s"]["stats"]["sum"]) == (3, 2, 5.0)
    empty = run({**data, "row_filters": [{"field": "region", "op": "eq", "value": "不存在"}]}, path=path)
    assert empty["share"] == {"id": "share", "rows": [], "total": 0, "hit_total": 0, "hit_share_pct": 0}
    assert empty["s"]["stats"] == {"count": 0, "min": None, "max": None, "avg": None, "sum": 0.0}
    assert [b["doc_count"] for b in empty["s"]["buckets"]] == [0, 0, 0]
    with pytest.raises(ValueError, match="单值文本"):
        run(data, path=path, share={**SHARE, "hit_field": "value"})
    with pytest.raises(ValueError, match="最多支持 15"):
        run(data, path=path, share={**SHARE, "exclude": [str(i) for i in range(16)]})
    for bad, reason in (
        ({"ranges": [{"from": 1}]}, "唯一"),
        ({"ranges": [{"key": "a","to": "10"}]}, "有效"),
        ({"ranges": list(reversed(STATS["ranges"]))}, "升序"),
        ({"ranges": [{"key": "a","from": 10,"to": 10}]}, "从小到大"),
        ({"stats_name": "same", "bucket_name": "same"}, "不能相同"),
    ):
        with pytest.raises(ValueError, match=reason):
            run(data, path=path, stats={**STATS, **bad})


def test_local_matches_real_native_es_for_both_denominators_and_numeric_ranges(local_metrics):
    url = os.getenv("DAT_DUAL665_TEST_ES")
    if not url:
        pytest.skip("Set DAT_DUAL665_TEST_ES to an isolated, disposable ES endpoint")
    idx = "dat-b-665-share-" + uuid4().hex
    es = Elasticsearch(url)
    assert es.info()["cluster_name"] == "dat-b-665-isolated"
    es.indices.create(index=idx, settings={"number_of_shards": 1, "number_of_replicas": 0},
                      mappings={"properties": {k: {"type": "double" if v == "number" else "keyword"} for k,v in TYPES.items()}})
    try:
        bulk(es, ({"_index": idx, "_id": row[0], "_source": {k:v for k,v in zip(TYPES,row) if v is not None}} for row in ROWS), refresh=True)
        local = run(local_metrics[1], path=local_metrics[0])
        native = run(_config(engine="elasticsearch", es_index=idx), es=es)
        check(local)
        check(native)
        assert local["share"] == native["share"] and local["s"]["buckets"] == native["s"]["buckets"]
        a, b = local["s"]["stats"], native["s"]["stats"]
        # Scope: these values and this explicit sample; never apply this absolute
        # tolerance to financial thresholds, larger magnitudes or other algorithms.
        assert a == pytest.approx(b, rel=0, abs=1e-8)
        for key, threshold in (("avg", 1432), ("max", 10000), ("min", 0)):
            assert (a[key] >= threshold) == (b[key] >= threshold)
    finally:
        es.indices.delete(index=idx)
        es.close()
