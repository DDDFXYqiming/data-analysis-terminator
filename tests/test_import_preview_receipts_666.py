"""Representative real ES of the same CSV/ZIP approval path used for DuckDB."""
import importlib
import json
import os
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from fastapi.testclient import TestClient

from terminator.api.analysis_setup import AnalysisSetup, starter
from terminator.data import es_import_merge
from tests.test_merge_local_666 import INITIAL, NEXT, csv, mixed, review


@pytest.fixture
def es_profile(tmp_path, monkeypatch):
    endpoint = os.environ.get("DAT_TEST_ES654_URL")
    if not endpoint:
        pytest.skip("requires disposable real Elasticsearch")
    assert urlsplit(endpoint).hostname in {"127.0.0.1", "localhost", "::1"}
    monkeypatch.setenv("ES_URL", endpoint)
    from terminator.config.settings import get_settings
    get_settings.cache_clear()
    app = importlib.import_module("terminator.api.app")
    profile = tmp_path / "profiles" / "tickets"
    profile.mkdir(parents=True)
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(app, "PROFILES_DIR", profile.parent)
    index = "dat666_test_" + uuid4().hex
    fields = dict(ticket="string", status="string", branch="string", month="date")
    data = dict(adapter="field_pool", es_index=index, required_fields=list(fields), field_types=fields,
                identity_fields=["ticket"])
    parts = starter(profile.name, "工单月报", data, "status", AnalysisSetup(identity_fields=["ticket"], time_field="month"),
                    {"html": [{"key": "page", "filename": "tickets.html"}]})
    for name, value in parts.items():
        (profile / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    with Elasticsearch(endpoint) as es:
        assert es.info()["cluster_name"].startswith("dat-es654-isolated-")
        es.indices.create(index=index, mappings={"properties": {f: {"type": "keyword"} for f in fields}})
        for i, line in enumerate(INITIAL.splitlines()):
            row = dict(zip(fields, line.split(",")))
            es.index(index=index, id=f"legacy-{i}", document=row, refresh=True)
        try:
            yield app, es, index
        finally:
            es.indices.delete(index=index)
            get_settings.cache_clear()


@pytest.mark.parametrize("archive", [False, True])
def test_es_review_cancel_update_and_noop(es_profile, archive):
    app, es, index = es_profile
    file = ("rows.zip", mixed()) if archive else ("rows.csv", csv(NEXT))
    with TestClient(app.create_app()) as client:
        cancelled, _ = review(client, file)
        assert cancelled["result"] is None
        assert client.post(f"/api/operations/{cancelled['id']}/reject",
                           json={"proof": cancelled["proof"]}).json()["status"] == "rejected"
        ticket, args = review(client, file)
        assert "新增 1 条、更新 1 条、相同或重复跳过 0 条，保留未匹配 1 条，共 3 条" in ticket["impact"][-1]
        assert es.count(index=index)["count"] == 2
        result = client.post(f"/api/operations/{ticket['id']}/confirm", **args)
        assert result.status_code == 200, result.text
        info = result.json()["result"]
        assert (info["added"], info["updated"], info["skipped"], info["targetRows"]) == (1, 1, 0, 3)
        assert es.get(index=index, id="legacy-0")["_source"]["branch"] == "甲"
        assert es.get(index=index, id="legacy-0")["_source"]["status"] == "已完成"
        assert es.count(index=index)["count"] == 3
        seen = es.get(index=index, id="legacy-0")["_seq_no"]
        ticket, args = review(client, file)
        assert "新增 0 条、更新 0 条、相同或重复跳过 2 条" in ticket["impact"][-1]
        result = client.post(f"/api/operations/{ticket['id']}/confirm", **args)
        assert result.status_code == 200, result.text
        assert result.json()["result"]["skipped"] == 2
        assert result.json()["result"]["targetRows"] == 3
        assert es.count(index=index)["count"] == 3
        assert es.get(index=index, id="legacy-0")["_seq_no"] == seen


def test_stale_plan_and_partial_receipt_are_distinct(es_profile, monkeypatch):
    app, es, index = es_profile
    file = ("rows.csv", csv(NEXT))
    with TestClient(app.create_app()) as client:
        ticket, args = review(client, file)
        # Existing row changes after the action was reviewed, even when total stays fixed.
        es.update(index=index, id="legacy-0", doc={"branch": "另一个更新"}, refresh=True)
        result = client.post(f"/api/operations/{ticket['id']}/confirm", **args)
        assert result.status_code == 409 and result.json()["detail"]["notWritten"], result.text
        saved = client.get(f"/api/operations/{ticket['id']}").json()
        assert saved["status"] == "changed" and saved["result"]["notWritten"]
        assert es.count(index=index)["count"] == 2

        ticket, args = review(client, file)
        real_bulk = es_import_merge.streaming_bulk

        def before_bulk(worker, actions, **kw):
            # Ordinary concurrent write on this synthetic test-only index.
            es.update(index=index, id="legacy-0", doc={"status": "人工处理中"}, refresh=True)
            yield from real_bulk(worker, actions, **kw)

        monkeypatch.setattr(es_import_merge, "streaming_bulk", before_bulk)
        result = client.post(f"/api/operations/{ticket['id']}/confirm", **args)
        assert result.status_code == 409, result.text
        saved = client.get(f"/api/operations/{ticket['id']}").json()
        assert saved["status"] == "failed"
        assert saved["result"] == result.json()["detail"]
        assert saved["result"]["partialWrite"] and saved["result"]["added"] == 1 and saved["result"]["updated"] == 0
        assert client.post(f"/api/operations/{ticket['id']}/confirm", **args).json()["status"] == "failed"
        assert es.get(index=index, id="legacy-0")["_source"]["status"] == "人工处理中"
        assert es.count(index=index)["count"] == 3

def test_only_keys_can_preview_add_only_and_new_index_is_not_created_on_review(es_profile):
    app, es, index = es_profile
    es.indices.delete(index=index)
    file = ("rows.csv", csv(NEXT))
    with TestClient(app.create_app()) as client:
        pending, args = review(client, file, [])
        assert "新增 2 条、更新 0 条" in pending["impact"][-1]
        assert not es.indices.exists(index=index)
        result = client.post(f"/api/operations/{pending['id']}/confirm", **args)
        assert result.status_code == 200, result.text
        assert es.count(index=index)["count"] == 2
        file = ("another.csv", csv(NEXT.replace("已完成", "不可覆盖")))
        next_ticket, args = review(client, file, [])
        assert "新增 0 条、更新 0 条、相同或重复跳过 2 条" in next_ticket["impact"][-1]
        result = client.post(f"/api/operations/{next_ticket['id']}/confirm", **args)
        assert result.status_code == 200, result.text
        found = es.search(index=index, query={"term": {"ticket": "001"}})["hits"]["hits"]
        assert len(found) == 1 and found[0]["_source"]["status"] == "已完成"


def test_empty_plan_is_bound_to_exact_index_and_origin(es_profile):
    _, es, existing = es_profile
    settings = dict(chunk_size=10, selected=[], create_mapping={"mappings": {"properties": {
        "ticket": {"type": "keyword"},
    }}}, origin="http://test-source")
    rows = [{"ticket": "001"}]

    def merge(name, **kw):
        return es_import_merge.merge(es, name, rows, ["ticket"], len(rows), lambda: True, **(settings | kw))

    first, second = existing + "_a", existing + "_b"
    trial = merge(first, preview=True)
    with pytest.raises(es_import_merge.StaleMergePlan):
        merge(second, expected_plan=trial["_mergePlan"])
    with pytest.raises(es_import_merge.StaleMergePlan):
        merge(first, origin="http://different-test-source", expected_plan=trial["_mergePlan"])
    assert not es.indices.exists(index=first)
    assert not es.indices.exists(index=second)


def test_recreated_same_name_after_review_does_not_write(es_profile):
    app, es, index = es_profile
    with TestClient(app.create_app()) as client:
        ticket, args = review(client, ("rows.csv", csv(NEXT)))
        before = es.indices.get_mapping(index=index)[index]["mappings"]
        first = es.get(index=index, id="legacy-0")["_source"]
        second = es.get(index=index, id="legacy-1")["_source"]
        es.indices.delete(index=index)
        es.indices.create(index=index, mappings=before)
        es.index(index=index, id="legacy-0", document=first, refresh=True)
        es.index(index=index, id="legacy-1", document=second, refresh=True)
        result = client.post(f"/api/operations/{ticket['id']}/confirm", **args)
        assert result.status_code == 409 and result.json()["detail"]["notWritten"], result.text
        assert es.count(index=index)["count"] == 2
        assert es.get(index=index, id="legacy-0")["_source"] == first


def test_name_swap_after_write_reports_acks_not_success(es_profile, monkeypatch):
    app, es, index = es_profile
    with TestClient(app.create_app()) as client:
        ticket, args = review(client, ("rows.csv", csv(NEXT)))
        real_bulk = es_import_merge.streaming_bulk

        def replace_after_write(worker, actions, **kw):
            yield from real_bulk(worker, actions, **kw)
            es.indices.refresh(index=index)
            current = es.search(index=index, size=10)["hits"]["hits"]
            mappings = es.indices.get_mapping(index=index)[index]["mappings"]
            es.indices.delete(index=index)
            es.indices.create(index=index, mappings=mappings)
            # Keep all IDs/values identical to show why per-record readback
            # alone cannot certify the original concrete index.
            for item in current:
                es.index(index=index, id=item["_id"], document=item["_source"], refresh=True)

        monkeypatch.setattr(es_import_merge, "streaming_bulk", replace_after_write)
        result = client.post(f"/api/operations/{ticket['id']}/confirm", **args)
        assert result.status_code == 409, result.text
        saved = client.get(f"/api/operations/{ticket['id']}").json()
        assert saved["status"] == "failed" and saved["result"]["partialWrite"]
        assert (saved["result"]["added"], saved["result"]["updated"]) == (1, 1)
        assert "同名索引已被更换" in saved["result"]["message"]
        assert "targetRows" not in saved["result"]
