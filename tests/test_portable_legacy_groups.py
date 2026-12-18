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

TYPES = {"ref": "keyword", "region": "keyword", "at": "date", "shop": "keyword", "category": "keyword", "hour": "integer"}
ROWS = [
    ("01", "甲", "2026-01-01", "B", "x", 2), ("02", "甲", "2026-01-31", "A", "a", 10),
    ("03", "甲", "2026-01-31", "A", None, 2), ("04", "甲", "2026-01-31", "B", "y", 10),
    ("05", "甲", "2026-02-01", "C", None, None), ("06", "甲", "2026-02-01", None, "a", None),
    ("07", "乙", "2026-02-01", "outside", "x", 24),
]
GROUP = {"id": "groups", "module": "terms_nested", "scope": "all", "field": "shop", "size": 3,
         "sub_agg": {"type": "terms", "field": "category", "size": 2}, "sub_agg_name": "by_category"}
HOUR = {"id": "hours", "module": "terms_nested", "scope": "all", "field": "hour", "size": 2,
        "sub_agg": {"type": "terms", "field": "shop", "size": 2}, "sub_agg_name": "by_shop"}
TOTAL = {"id": "record_count", "module": "count_total", "scope": "all"}


def config(**overrides):
    return {"adapter": "field_pool", "field_types": TYPES, "required_fields": list(TYPES), "date_field": "at",
            "identity_fields": ["ref"], **overrides}


def write_csv(path, rows=ROWS):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(TYPES)
        w.writerows(rows)


@pytest.fixture
def local(tmp_path):
    path = tmp_path / "profiles" / "groups"
    path.mkdir(parents=True)
    data = config(engine="duckdb", dataset_id=dataset.new_id())
    src = tmp_path / "source.csv"
    write_csv(src)
    dataset.import_local(path, data, src, replace=True)
    return path, data, src


def limited(data):
    return {**data, "row_filters": [{"field": "region", "op": "eq", "value": "甲"}]}


def run(data, path, metrics=(GROUP, HOUR, TOTAL), es=None, start=None, end=None):
    context = {**query_context(start, end, data, ""), "data_profile": data, "profile_path": str(path)}
    return execute_metrics(es, tuple(m["id"] for m in metrics), list(metrics), context)


def test_builtin_configs_require_actual_declared_types():
    profile_dir = Path(__file__).resolve().parents[1] / "profiles"
    adapter = LOCAL_ADAPTERS["terms_nested"]
    for name, wanted in (("mock_library", 3), ("mock_cafe", 3), ("mock_gameops", 3), ("mock_compat193", 1)):
        data = yaml.safe_load((profile_dir / name / "data.yaml").read_text(encoding="utf-8"))
        raw = yaml.safe_load((profile_dir / name / "metrics.yaml").read_text(encoding="utf-8"))["metrics"]
        metrics = [m for m in raw if m["module"] == "terms_nested" and m.get("sub_agg", {}).get("type") == "terms"]
        assert len(metrics) == wanted
        for m in metrics:
            d = MetricDefinition(id=m["id"], module=m["module"], params={k: v for k, v in m.items() if k not in ("id", "module")})
            if name == "mock_compat193":
                assert m["sub_agg"]["field"] not in data["field_types"]
                with pytest.raises(ValueError, match="未声明字段"):
                    adapter.prepare(d, {"data_profile": data})
            else:
                assert adapter.plan(adapter.prepare(d, {"data_profile": data})).fields() == {m["field"], m["sub_agg"]["field"]}


def test_scoped_counts_rank_and_missing_values(local):
    path, data, _ = local
    result = run(limited(data), path, start="2026-01-01", end="2026-01-31")
    assert result["record_count"]["total"] == 6
    groups = result["groups"]
    assert [(r["key"], r["count"]) for r in groups["items"]] == [("A", 2), ("B", 2), ("C", 1)]
    assert groups["items"][0]["by_category"] == [{"key": "a", "count": 1}]
    assert groups["items"][2]["by_category"] == []  # parent exists, no invented child
    assert [r["key"] for r in result["hours"]["items"]] == [2, 10]  # numeric, not text order
    assert [r["key"] for r in groups["items"][1]["by_category"]] == ["x", "y"]
    current = [{**m, "scope": "current"} for m in (GROUP, TOTAL)]
    filtered = run(limited(data), path, current, start="2026-02-01", end="2026-02-01")
    assert filtered["record_count"]["total"] == 2
    assert filtered["groups"]["items"] == [{"key": "C", "count": 1, "by_category": []}]


@pytest.mark.parametrize(("metric", "message"), [
    ({**GROUP, "base_filter": {"match_all": {}}}, "原生筛选"),
    ({**GROUP, "exclude": ["A"]}, "排除项"),
    ({**GROUP, "sub2_agg": {"type": "terms", "field": "hour"}}, "第三层"),
    ({**GROUP, "sub_agg": {"type": "stats", "field": "hour"}}, "均值"),
    ({**GROUP, "sub_agg": {**GROUP["sub_agg"], "order": "key"}}, "自定义聚合"),
    ({**GROUP, "keep_blank": True}, "本地导入将空白"),
    ({**GROUP, "sub_agg_name": "count"}, "不能与已有"),
])
def test_rejects_ambiguous_native_only_modes(local, metric, message):
    path, data, _ = local
    with pytest.raises(ValueError, match=message):
        run(limited(data), path, [metric])


def test_oversize_parents_children_and_incompatible_types(local):
    path, data, _ = local
    with pytest.raises(RuntimeError, match="父分组超过完整"):
        run(limited(data), path, [{**GROUP, "size": 2}])
    with pytest.raises(RuntimeError, match="子分组超过完整"):
        run(limited(data), path, [{**GROUP, "sub_agg": {**GROUP["sub_agg"], "size": 1}}])
    with pytest.raises(ValueError, match="分析型文本"):
        run({**limited(data), "field_types": {**TYPES, "shop": "string"}}, path, [GROUP])
    with pytest.raises(ValueError, match="多值"):
        run({**limited(data), "field_types": {**TYPES, "category": "string_list"}}, path, [GROUP])


def test_real_two_shards_match_and_native_approximation_stays_native(local):
    url = os.getenv("DAT_DUAL665_TEST_ES")
    if not url:
        pytest.skip("Requires a disposable isolated Elasticsearch 8.x")
    with Elasticsearch(url) as es:
        assert es.info()["cluster_name"] == "dat-b-665-isolated"
        name = "dat-b-665-groups2-" + uuid4().hex
        path, data, src = local
        mapping = {"properties": {key: {"type": kind} for key, kind in TYPES.items()}}
        es.indices.create(index=name, settings={"number_of_shards": 2, "number_of_replicas": 0}, mappings=mapping)
        alias = name + "-scope"
        try:
            es.indices.put_alias(index=name, name=alias, filter={"term": {"region": "甲"}})
            remote = config(engine="elasticsearch", es_index=alias)
            bulk(es, ({"_index": name, "_id": row[0], "_source": dict(zip(TYPES, row))} for row in ROWS), refresh=True)
            assert run(remote, path, es=es) == run(limited(data), path)
            narrow = [{**m, "scope": "current"} for m in (GROUP, HOUR, TOTAL)]
            for start, end in (("2026-02-01", "2026-02-01"), ("2026-03-01", "2026-03-31")):
                assert run(remote, path, narrow, es=es, start=start, end=end) == run(limited(data), path, narrow, start=start, end=end)

            routed = {}
            for k in range(40):
                routing = str(k)
                shard = es.search_shards(index=name, routing=routing)["shards"][0][0]["shard"]
                routed[shard] = routing
                if len(routed) == 2:
                    break
            assert len(routed) == 2
            extra = [(f"extra-{i}-{shard}", "甲", "2026-01-02", "B", f"g{shard}-{i}", 2)
                     for shard in routed for i in range(65)]
            bulk(es, ({"_index": name, "_id": r[0], "_routing": routed[int(r[0][-1])],
                       "_source": dict(zip(TYPES, r))} for r in extra), refresh=True)
            native = run(remote, path, [GROUP], es=es)["groups"]["buckets"][0]["by_category"]
            assert native["doc_count_error_upper_bound"] > 0 and native["sum_other_doc_count"] > 0
            write_csv(src, [*ROWS, *extra])
            dataset.import_local(path, data, src, replace=True)
            with pytest.raises(RuntimeError, match="子分组超过完整"):
                run(limited(data), path, [GROUP])
        finally:
            es.indices.delete(index=name)
