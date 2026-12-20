from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch, helpers
from fastapi.testclient import TestClient

from scripts.seed_es_text_review_sample import MAPPING, PROFILE, rows
from terminator.analysis.metrics import execution
from terminator.analysis.metrics.result_contract import describe, validate_links
from terminator.analysis.metrics.standalone import _record_scan, topic_text_review
from terminator.analysis.metrics.standalone.topic_facts import Module
from terminator.api.schema_samples import from_schema
from terminator.config.profile import read_profile
from terminator.config.schema import MetricDefinition
from terminator.data.es_client import IncompleteSearch
from terminator.data.query_scope import query_context

ROOT = Path(__file__).resolve().parents[1] / "profiles" / PROFILE
CONFIG = read_profile(str(ROOT))
DATA = CONFIG["data"]
METRIC = CONFIG["metrics"]["metrics"][0]


def normalize(facts, **params):
    metric = MetricDefinition(id="audit", module="topic_facts",
                              params={**{k:v for k,v in METRIC.items() if k not in ("id","module")}, **params})
    return Module().normalize_pages(metric, [[{"_source": r} for r in facts]], {"data_profile": DATA})


def compute(es, data=DATA, metric=METRIC, period=None):
    cfg = {**data, **({"target_month": period} if period else {})}
    ctx = {**query_context(None, None, cfg, ""), "data_profile": cfg}
    return execution.execute_metrics(es, (metric["id"],), [metric], ctx)[metric["id"]]


def assert_initial(result):
    [summary] = result["text_review_summary_rows"]
    assert (summary["observed"], summary["valid_text"], summary["blank_text"], summary["invalid_text"]) == (8,6,1,1)
    assert (summary["short_count"], summary["distinct_text"], summary["exact_records"], summary["keyword_records"]) == (5,5,2,5)
    assert (summary["word_count"], summary["duplicate_words"]) == (2,1)
    def group(row):
        return tuple(row[key] for key in ("region","category","subcategory","theme","month"))
    by_group = {group(r):r for r in result["text_review_group_rows"]}
    a = ("北", "A", "A01", "设备", "2026-01")
    b = ("北", "B", "B01", "设备", "2026-01")
    assert [by_group[a][k] for k in ("observed","distinct_text","short_count","exact_records","keyword_records")] == [4,3,3,2,4]
    assert by_group[b]["keyword_records"] == 0
    assert by_group["北", "A", "A01", "设备", "2026-02"]["keyword_records"] is None
    first = [r for r in result["text_review_word_rows"] if group(r)==a]
    assert [(r["word_slot"], r["matching_records"], r["overlap_occurrences"]) for r in first] == [(1,4,11),(2,3,7)]
    assert result["complete"] is True and result["approximate"] is False
    for token in ("哈哈", "91234567890", "synthetic-private-", "SYNTHETIC_PRIVATE_TOPIC", "林样例", "32147"):
        assert token not in str(result)
    contract = describe("topic_facts", METRIC)["rowSets"]
    assert all(set(result[key][0]) == set(value) for key, value in contract.items())


def test_private_result_and_legacy_branch(monkeypatch):
    raw = list(rows())
    assert_initial(normalize(raw))
    capped = normalize(raw, topic_review_short_max=4)
    assert capped["text_review_summary_rows"][0]["short_count"] == 3
    unknown = normalize(raw, topic_review_exact_text=None, topic_review_words=[])
    assert unknown["text_review_summary_rows"][0]["exact_records"] is None
    assert unknown["text_review_summary_rows"][0]["keyword_records"] is None and not unknown["text_review_word_rows"]
    bad = [{**raw[0], "region": "https://example.org/private/me", "family": "9876543212345"}]
    group = normalize(bad)["text_review_group_rows"][0]
    assert group["region"].startswith("未公开组 ") and group["category"].startswith("未公开组 ")
    assert "example.org" not in str(group) and "9876543212345" not in str(group)
    two = [{**raw[0], "region":who, "label":badge} for who, badge in
           [("林样例", "32147"), ("周测试", "2851")]]
    aliases = normalize(two, topic_review_public_labels=[])["text_review_group_rows"]
    assert len(aliases) == 2 and len({r["region"] for r in aliases}) == 2 and len({r["theme"] for r in aliases}) == 2
    assert {r["observed"] for r in aliases} == {1} and {r["month"] for r in aliases} == {"2026-01"}
    assert all(token not in str(aliases) for token in ("林样例", "32147", "周测试", "2851", "A01"))
    for invalid in ("region:https://example.org/me", "region:9876543212345", "month:2026-01", "theme:未公开组 1"):
        with pytest.raises(ValueError, match="公开分类白名单"):
            normalize(raw, topic_review_public_labels=[invalid])
    legacy = normalize(raw, topic_text_review=False)
    assert legacy["ranked"] and legacy["sample_size"] == 8 and "text_review_group_rows" not in legacy
    for mod in ("topic_hotspots","top_topics","topic_coverage"):
        child = {"id":"consumer", "module":mod,"inputs":{"facts":METRIC["id"]}}
        with pytest.raises(ValueError, match="保留原主题事实"):
            validate_links([child], {METRIC["id"]:METRIC})
        validate_links([child], {METRIC["id"]:{**METRIC,"topic_text_review":False}})
    for kwargs in ({"scope":"all"},{"province_field":"body"},{"topic_review_words":[""]},
                   {"topic_review_words":["x"]*21},{"topic_review_axes":["not_valid"]}):
        with pytest.raises(ValueError):
            normalize(raw, **kwargs)
    with pytest.raises(ValueError, match="未生成部分汇总"):
        normalize([{**raw[0], "body":"x"*4097}])
    monkeypatch.setattr(topic_text_review,"MAX_ROWS",2)
    with pytest.raises(ValueError, match="未生成部分汇总"):
        normalize(raw)


@pytest.mark.parametrize("indicated,pages", [({"relation":"gte","value":8},[8]),({"relation":"eq","value":8},[3])])
def test_actual_coverage_required(monkeypatch, indicated, pages):
    def forced(*_args):
        for n in pages:
            yield {"hits": {"total":indicated,"hits":[{"_source":r} for r in list(rows())[:n]]}}
    monkeypatch.setattr(execution,"scroll_pages",forced)
    with pytest.raises(RuntimeError,match="准确明细总数|未读取全部分页"):
        compute(object())


def test_preview_failure_and_reject_invalid_save(monkeypatch,tmp_path):
    from terminator.api import modules
    app=importlib.import_module("terminator.api.app")
    profile=tmp_path/"profiles"/PROFILE
    shutil.copytree(ROOT, profile)
    monkeypatch.setattr(app,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(app,"REPO_ROOT",tmp_path)
    assert METRIC["id"] not in from_schema(read_profile(str(profile)), [METRIC])
    assert all(p["type"] in ("string", "integer", "boolean") or
               (p["type"] == "array" and p.get("itemType") == "string")
               for p in modules.module_schema("topic_facts")["params"])

    def fail(*_a,**_kw):
        raise IncompleteSearch("分页不完整")

    monkeypatch.setattr(modules,"run_metric_preview",fail)
    with TestClient(app.create_app()) as client:
        result=client.post("/api/metrics/preview",json={"profile":PROFILE,"metric":METRIC})
        assert result.status_code==400 and "真实试跑失败" in result.text and "mock" not in result.json()
        bad=client.post(f"/api/profiles/{PROFILE}/metrics",
                        json={"module":"topic_facts","id":METRIC["id"],"expected_metric":json.dumps(METRIC),
                              "params":{"province_field":"body"}})
        assert bad.status_code==400 and "脱敏分组" in bad.text


def test_real_es_paged_months_and_complete_legacy_projection(monkeypatch):
    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for an isolated Elasticsearch")
    if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):
        pytest.fail("real ES fixture writes require an isolated loopback endpoint")
    index = "dat-test-es-text-" + uuid4().hex
    data = {**DATA, "es_index": index}
    monkeypatch.setattr(_record_scan,"_PAGE_SIZE",3)
    with Elasticsearch(url) as es:
        if es.info().get("cluster_name") not in ("isolated-794-text-a-7346", "dat-synthetic-794"):
            pytest.fail("ES fixture refuses to create data outside its dedicated cluster")
        es.indices.create(index=index,settings={"number_of_replicas":0},mappings={"properties":MAPPING})
        try:
            def add(facts):
                helpers.bulk(es, ({"_index":index,"_source":r,"_id":r["rid"]} for r in facts),refresh=True)

            add(rows())
            assert_initial(compute(es,data))
            legacy=compute(es,data,{**METRIC,"topic_text_review":False})
            assert legacy["ranked"] and legacy["sample_size"]==8
            assert compute(es,data,period="2026-03")["text_review_summary_rows"][0]["status"]=="empty_scope"
            add(rows(append=True))
            values = compute(es,data)["text_review_summary_rows"][0]
            assert tuple(values[k] for k in ("observed","valid_text","short_count","exact_records","keyword_records")) == (10,7,6,3,6)
            march = compute(es,data,period="2026-03")
            assert {row["theme"] for row in march["text_review_group_rows"]}=={"设备","信息不足"}
            assert march["text_review_summary_rows"][0]["observed"]==2
        finally:
            es.indices.delete(index=index)
