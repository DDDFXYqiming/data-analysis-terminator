"""Run optional E2E against a disposable Elasticsearch 8 deployment."""
from __future__ import annotations

import importlib
import os
import uuid

import pytest
import yaml
from elasticsearch import Elasticsearch
from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api.es_month_append import _bounds, _month, es_month_append_router
from terminator.config.settings import get_settings
from terminator.data.importer import build_es_mapping

app_module = importlib.import_module("terminator.api.app")


def test_month_scope():
    assert _bounds("2026-12") == ("2026-12-01", "2027-01-01")
    assert _month(202603) == "2026-03"
    assert _month("2026-13") is None


def config(target):
    types = {
        "order_id": "keyword", "date_raw": "datetime", "closed": "datetime",
        "category_raw": "keyword", "category": "keyword", "hours": "number",
        "report_date": "date", "data_month": "keyword",
    }
    columns = [{"key": "key", "label": "分类"}, {"key": "count", "label": "数量"}]
    return {
        "data": {
            "engine": "elasticsearch", "adapter": "field_pool", "es_index": target,
            "required_fields": list(types), "field_types": types, "identity_fields": ["order_id"],
            "no_empty_fields": ["order_id", "date_raw"], "target_month": "202603",
            "date_field": "report_date", "month_field": "data_month",
            "field_aliases": {"原始发生时间": "date_raw", "原始分类": "category_raw"},
            "derived_fields": {
                "report_date": {"op": "date", "source": "date_raw", "format": "%Y-%m-%d"},
                "category": {"op": "lookup", "source": "category_raw", "values": {"x": "甲", "y": "乙"}},
                "hours": {"op": "elapsed_hours", "source": "date_raw", "end": "closed"},
            },
        },
        "metrics": {"metrics": [{"id": "groups", "module": "terms_distribution", "field": "category"}]},
        "report": {"title": "安全补月测试", "chapters": [{"id": "root", "title": "报告", "sections": [{
            "id": "summary", "title": "分类统计", "renderer": "table_section", "metrics": ["groups"],
        }]}]},
        "render": {
            "ledgers": {"qa": {"metric": "groups", "sheets": [
                {"sheet_name": "分类台账", "rows": "items", "columns": columns},
            ]}},
            "content_templates": {"sections": {"summary": {"blocks": [
                {"type": "table", "title": "真实分类表", "metric": "groups", "rows": "items", "columns": columns},
            ]}}},
        },
    }


def save_profile(directory, target):
    directory.mkdir(parents=True, exist_ok=True)
    for file, value in config(target).items():
        (directory / f"{file}.yaml").write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False))


def seed(es, source, target):
    fields = {
        "order_id": "keyword", "date_raw": "date", "closed": "date", "category_raw": "keyword",
        "category": "keyword", "hours": "double", "report_date": "date", "data_month": "keyword",
    }
    source_fields = {"order_id": "keyword", "原始发生时间": "date", "closed": "date",
                     "原始分类": "keyword", "data_month": "keyword",
                     "category": "keyword", "hours": "double"}
    for name, schema in ((source, source_fields), (target, fields)):
        mapping = build_es_mapping(schema)["mappings"]
        es.indices.create(index=name, settings={"number_of_replicas": 0},
                          mappings={"dynamic": "strict", **mapping})
    for month in ("01", "02"):
        es.index(index=target, id=month, document={
            "order_id": month, "report_date": "2026-" + month + "-05", "data_month": "2026" + month,
            "category": "旧", "hours": 1,
        })
    for key, klass in (("first", "x"), ("second", "x"), ("third", "y")):
        es.index(index=source, id=key, document={
            "order_id": "SAME", "原始发生时间": "2026-03-05T10:00:00", "closed": "2026-03-05T12:30:00",
            "原始分类": klass, "data_month": "202603", "category": "旧派生", "hours": 999,
        })
    es.indices.refresh(index=[source, target])


@pytest.fixture
def live(tmp_path, monkeypatch):
    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("requires DAT_TEST_ES_URL for disposable Elasticsearch")
    monkeypatch.setenv("ES_URL", url)
    suffix = uuid.uuid4().hex[:10]
    source = "dat-month-src-" + suffix
    target = "dat-month-dest-" + suffix
    monkeypatch.setenv("ES_PROFILE_BIND_INDEX", source)
    get_settings.cache_clear()
    root = tmp_path / "profiles"
    save_profile(root / "sample", target)
    monkeypatch.setattr(app_module, "PROFILES_DIR", root)
    app = FastAPI()
    app.include_router(es_month_append_router(root))
    with Elasticsearch(url) as es, TestClient(app) as client:
        seed(es, source, target)
        try:
            yield es, client, source, target
        finally:
            es.indices.delete(index=[source, target])
            get_settings.cache_clear()


def test_late_month_append_real_es_replay_and_existing_month(live):
    es, client, source, target = live
    endpoint = "/api/profiles/sample/es-month-append/"
    body = {"source": source, "month": "2026-03"}
    assert client.get(endpoint + "source").json() == {"source": source, "target": target}
    assert client.post(endpoint + "review", json={**body, "source": target}).status_code == 403
    jan = client.post(endpoint + "review", json={**body, "month": "2026-01"}).json()
    assert not jan["review"] and any("已有非本次" in error for error in jan["issues"])
    response = client.post(endpoint + "review", json=body)
    assert response.is_success, response.text
    plan = response.json()
    assert plan["targetMonths"] == ["2026-02", "2026-01"], plan
    assert plan["estimatedNew"] == 3
    request = {**body, "review": plan["review"]}
    assert es.count(index=target)["count"] == 2
    done = client.post(endpoint + "commit", json=request)
    assert done.is_success and done.json() == {
        **body, "target": target, "rows": 3, "added": 3, "verified": 3, "status": "complete"
    }, done.text
    replay = client.post(endpoint + "commit", json=request).json()
    assert replay["added"] == 0 and replay["verified"] == 3 and replay["status"] == "complete", replay
    result = es.search(index=target, query={"term": {"data_month": "202603"}})["hits"]["hits"]
    assert len(result) == 3 and {hit["_source"]["order_id"] for hit in result} == {"SAME"}
    assert sorted(hit["_source"]["category"] for hit in result) == ["乙", "甲", "甲"]
    assert {hit["_source"]["hours"] for hit in result} == {2.5}
    assert es.get(index=source, id="first")["_source"]["hours"] == 999
    assert es.get(index=target, id="01")["_source"]["category"] == "旧"


def test_blocks_mixed_month_and_incompatible_mapping_without_writing(live):
    es, client, source, target = live
    endpoint = "/api/profiles/sample/es-month-append/review"
    body = {"source": source, "month": "2026-03"}
    es.update(index=source, id="first", doc={"data_month": "202602"}, refresh=True)
    result = client.post(endpoint, json=body).json()
    assert result["review"] is None and "跨月" in result["issues"][0]
    es.update(index=source, id="first", doc={"data_month": "202603"}, refresh=True)
    es.indices.put_mapping(index=target, properties={"new_column": {"type": "boolean"}})
    original = config(target)
    original["data"]["field_types"]["new_column"] = "boolean"
    root = app_module.PROFILES_DIR
    (root / "sample" / "data.yaml").write_text(yaml.safe_dump(original["data"], allow_unicode=True))
    result = client.post(endpoint, json=body).json()
    assert result["review"] is None and "来源缺少字段" in result["issues"][0], result
    assert es.count(index=target)["count"] == 2


def test_verified_partial_write_can_resume_without_duplicates(live, monkeypatch):
    es, client, source, target = live
    endpoint = "/api/profiles/sample/es-month-append/"
    body = {"source": source, "month": "2026-03"}
    response = client.post(endpoint + "review", json=body)
    assert response.is_success and response.json()["review"], response.text
    request = {**body, "review": response.json()["review"]}
    original_bulk = Elasticsearch.bulk

    def partial(self, **kwargs):
        docs = kwargs["operations"]
        kwargs["operations"] = docs[:2]
        response = original_bulk(self, **kwargs)
        return {"items": response["items"] + [
            {"create": {"_index": target, "_id": header["create"]["_id"], "status": 429}}
            for header in docs[2::2]
        ]}
    with monkeypatch.context() as session:
        session.setattr(Elasticsearch, "bulk", partial)
        receipt = client.post(endpoint + "commit", json=request).json()
        assert receipt["status"] == "incomplete" and receipt["added"] == receipt["verified"] == 1, receipt
    assert es.count(index=target)["count"] == 3
    resumed = client.post(endpoint + "commit", json=request).json()
    assert resumed["status"] == "complete" and resumed["added"] == 2 and resumed["verified"] == 3, resumed
    assert es.count(index=target)["count"] == 5
