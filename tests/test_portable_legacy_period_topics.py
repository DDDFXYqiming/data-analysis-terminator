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

TYPES = {"line": "string", "at": "date", "topic": "string", "flag": "string", "object": "string",
         "region": "string", "category": "string", "subcategory": "string", "content": "string"}
ROWS = [
    ("1", "2026-01-30", "检索", "超时", "目录", "甲区", "检索", "目录", "样例甲"),
    ("2", "2026-02-01", "检索", "", "目录", "甲区", "检索", "目录", "样例甲"),
    ("3", "2026-02-01", "检索", "", "目录", "甲区", "检索", "目录", "样例甲"),
    ("4", "2026-04-01", "登录", "", "入口", "乙区", "账户", "登录", "样例乙"),
    ("5", "2026-04-01", "登录", "", "入口", "乙区", "账户", "登录", "样例乙"),
    ("6", "2026-04-02", "待分类", "", "入口", "乙区", "账户", "登录", "样例丙"),
]
TIME = [
    *({"id": "period_" + grain, "module": "date_histogram", "field": "at", "calendar_interval": grain}
      for grain in ("day", "1w", "1M", "quarter", "year")),
    {"id": "monthly", "module": "monthly_comparison", "field": "at"},
]
TOPICS = [
    {"id": "verified_topics", "module": "topic_facts"},
    {"id": "coverage", "module": "topic_coverage", "inputs": {"facts": "verified_topics"}, "display_top_n": 1},
    {"id": "hotspots", "module": "topic_hotspots", "inputs": {"facts": "verified_topics"}},
    {"id": "subcategories", "module": "subcategory_topics", "inputs": {"facts": "verified_topics"}},
]


@pytest.fixture
def local_cfg(tmp_path):
    path = tmp_path / "profiles" / "patterns"
    path.mkdir(parents=True)
    local = _config(engine="duckdb", dataset_id=dataset.new_id())
    file = tmp_path / "rows.csv"
    with file.open("w", encoding="utf-8", newline="") as f:
        c = csv.writer(f)
        c.writerow(TYPES)
        c.writerows(ROWS)
    dataset.import_local(path, local, file, replace=True)
    return path, local


def _config(**override):
    return {"adapter": "field_pool", "date_field": "at", "field_types": TYPES, "required_fields": list(TYPES),
            "identity_fields": ["line"], "theme_fallbacks": ["待分类"], **override}


def _compute(data, definitions, *, path=None, es=None, start=None, end=None):
    context = {**query_context(start, end, data, ""), "data_profile": data, "profile_path": str(path),
               "labels": {"coverage_rows": {"hit": "入榜", "miss": "未入榜"}, "over24_label": "超时"}}
    return execute_metrics(es, tuple(m["id"] for m in definitions), definitions, context)


def test_period_legacy_gap_and_protected_scope(local_cfg):
    path, data = local_cfg
    scope = _compute(data, TIME, path=path)
    assert scope["monthly"]["buckets"] == [
        {"key": 1767225600000, "key_as_string": "2026-01", "doc_count": 1},
        {"key": 1769904000000, "key_as_string": "2026-02", "doc_count": 2},
        {"key": 1772323200000, "key_as_string": "2026-03", "doc_count": 0},
        {"key": 1775001600000, "key_as_string": "2026-04", "doc_count": 3},
    ]
    assert {item["key"]: item["count"] for item in scope["period_day"]["points"]}["2026-03-31"] == 0
    assert _compute(data, TIME, path=path, start="2026-03-01", end="2026-03-31")["monthly"]["buckets"] == []
    limited = _compute({**data, "row_filters": [{"field": "region", "op": "eq", "value": "甲区"}]}, TIME, path=path)
    assert [x["doc_count"] for x in limited["monthly"]["buckets"]] == [1, 2]
    with pytest.raises(ValueError, match="时区"):
        _compute({**data, "timezone": "+08:00"}, TIME, path=path)
    with pytest.raises(ValueError, match="子分组"):
        _compute(data, [{**TIME[-1], "breakdowns": {"hidden": {"field": "region"}}}], path=path)
    with pytest.raises(ValueError, match="粒度"):
        _compute(data, [{**TIME[0], "calendar_interval": "hour"}], path=path)


def test_only_genuine_scoped_facts_and_no_prompt(local_cfg, monkeypatch):
    from terminator.analysis.metrics.standalone import top_topics

    monkeypatch.setattr(top_topics, "_meanings", lambda *args, **kwargs: pytest.fail("local facts must not call model"))
    path, data = local_cfg
    values = _compute(data, TOPICS, path=path)
    assert values["verified_topics"]["sample_size"] == 6
    assert values["coverage"]["covered_count"] == 3 and values["coverage"]["label_coverage"]["matched_count"] == 5
    assert values["hotspots"]["national_rows"][0]["theme"] == "检索"
    assert values["subcategories"]["covered_count"] == 5
    limited = _compute({**data, "row_filters": [{"field": "region", "op": "eq", "value": "乙区"}]}, TOPICS, path=path)
    assert limited["coverage"]["sample_size"] == 3 and limited["coverage"]["covered_count"] == 2
    assert limited["hotspots"]["national_rows"][0]["theme"] == "登录"
    impostor = {"id": "verified_topics", "module": "count_total"}
    with pytest.raises(ValueError, match="需要 topic_facts"):
        _compute(data, [impostor, TOPICS[1]], path=path)
    with pytest.raises(ValueError, match="不会将原文发送"):
        _compute(data, [TOPICS[0], {**TOPICS[2], "meaning_prompt": "模拟字段"}], path=path)
    with pytest.raises(ValueError, match="本地只接受"):
        _compute(data, [TOPICS[0], {**TOPICS[3], "inputs": {"facts": "verified_topics", "assessment": "verified_topics"}}], path=path)


def test_real_es_vs_local_period_and_topic_facts(local_cfg):
    url = os.getenv("DAT_DUAL665_TEST_ES")
    if not url:
        pytest.skip("Set DAT_DUAL665_TEST_ES to an isolated, disposable ES endpoint")
    es = Elasticsearch(url)
    assert es.info()["cluster_name"] == "dat-b-665-isolated"
    idx = "dat-b-665-topics-" + uuid4().hex
    es.indices.create(index=idx, settings={"number_of_shards": 1, "number_of_replicas": 0},
                      mappings={"properties": {k: {"type": "date" if v == "date" else "keyword"} for k, v in TYPES.items()}})
    try:
        bulk(es, ({"_index": idx, "_id": row[0], "_source": dict(zip(TYPES, row))} for row in ROWS), refresh=True)
        path, data = local_cfg
        remote = _config(engine="elasticsearch", es_index=idx)
        for start, end in ((None, None), ("2026-02-01", "2026-04-01"), ("2026-03-01", "2026-03-31")):
            result = _compute(data, TIME + TOPICS, path=path, start=start, end=end)
            match = _compute(remote, TIME + TOPICS, es=es, start=start, end=end)
            assert result == match, (start, end)
    finally:
        es.indices.delete(index=idx)
        es.close()
