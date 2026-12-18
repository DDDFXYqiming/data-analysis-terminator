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
        assert (info["added"], info["updated"], info["skipped"]) == (1, 1, 0)
        assert es.get(index=index, id="legacy-0")["_source"]["branch"] == "甲"
        assert es.get(index=index, id="legacy-0")["_source"]["status"] == "已完成"
        assert es.count(index=index)["count"] == 3
        seen = es.get(index=index, id="legacy-0")["_seq_no"]
        ticket, args = review(client, file)
        assert "新增 0 条、更新 0 条、相同或重复跳过 2 条" in ticket["impact"][-1]
        result = client.post(f"/api/operations/{ticket['id']}/confirm", **args)
        assert result.status_code == 200, result.text
        assert result.json()["result"]["skipped"] == 2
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
