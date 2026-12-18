"""Actual Elasticsearch responses through the existing explicitly confirmed append action."""
import importlib
import json
import os
from io import BytesIO
from itertools import islice
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import ZipFile

import pytest
from elasticsearch import Elasticsearch
from fastapi.testclient import TestClient

from terminator.api.analysis_setup import AnalysisSetup, starter
from terminator.data import importer
from terminator.config.settings import get_settings


@pytest.fixture
def es_append(tmp_path, monkeypatch):
    endpoint = os.environ.get("DAT_TEST_ES654_URL")
    if not endpoint:
        pytest.skip("requires disposable Elasticsearch")
    assert urlsplit(endpoint).hostname in {"127.0.0.1", "::1", "localhost"}
    monkeypatch.setenv("ES_URL", endpoint)
    get_settings.cache_clear()
    app = importlib.import_module("terminator.api.app")
    profile = tmp_path / "profiles" / "append"
    profile.mkdir(parents=True)
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(app, "PROFILES_DIR", profile.parent)
    index = "dat666_append_test_" + uuid4().hex
    fields = dict(ticket="string", status="string", day="date")
    data = dict(adapter="field_pool", es_index=index, required_fields=list(fields), field_types=fields)
    parts = starter("append", "工单追加验证", data, "status", AnalysisSetup(time_field="day"), {})
    for name, value in parts.items():
        (profile / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    with Elasticsearch(endpoint) as es:
        assert es.info()["cluster_name"].startswith("dat-es654-isolated-")
        es.indices.create(index=index, mappings={"properties": {
            "ticket": {"type": "keyword"}, "status": {"type": "integer"}, "day": {"type": "date"},
        }})
        try:
            yield app, es, index
        finally:
            es.indices.delete(index=index)
            get_settings.cache_clear()


def source(rows, zipped=False):
    content = ("ticket,status,day\n" + "".join(f"{key},{status},2026-02-03\n" for key, status in rows)).encode()
    if not zipped:
        return "append.csv", content
    stream = BytesIO()
    with ZipFile(stream, "w") as output:
        output.writestr("rows.csv", content)
    return "append.zip", stream.getvalue()


def confirmed_args(client, file):
    head = client.post("/api/profiles/append/import/headers", files={"file": file})
    assert head.status_code == 200, head.text
    result = head.json()
    request = {"kind": "import", "profile": "append", "requestId": uuid4().hex,
               "recreate": False, "appendByContent": True, "mapping": {k: k for k in result["headers"]},
               **{k: result[k] for k in ("filename", "sha256", "revision", "archiveToken") if k in result}}
    preview = client.post("/api/operations/review", json=request)
    assert preview.status_code == 200, preview.text
    action = preview.json()
    return action["id"], dict(data={"request": json.dumps(request), "proof": action["proof"]},
                              files=None if result.get("archiveToken") else {"file": file})


@pytest.mark.parametrize("zipped", [False, True])
def test_explicit_append_partly_rejected_is_not_done(es_append, zipped):
    app, es, index = es_append
    file = source([("001", "1"), ("002", "非法数字"), ("003", "3")], zipped)
    with TestClient(app.create_app()) as client:
        op, args = confirmed_args(client, file)
        result = client.post(f"/api/operations/{op}/confirm", **args)
        assert result.status_code == 409, result.text
        saved = client.get(f"/api/operations/{op}").json()
        counts = saved["result"]
        assert saved["status"] == "failed" and counts == result.json()["detail"]
        assert counts["partialWrite"]
        assert (counts["success"], counts["failed"], counts["unconfirmed"]) == (2, 1, 0)
        assert es.indices.refresh(index=index)["_shards"]["failed"] == 0
        assert es.count(index=index)["count"] == 2
        assert client.post(f"/api/operations/{op}/confirm", **args).json()["status"] == "failed"
        new_op, new_args = confirmed_args(client, file)
        assert client.post(f"/api/operations/{new_op}/confirm", **new_args).status_code == 409
        es.indices.refresh(index=index)
        assert es.count(index=index)["count"] == 2, "a deliberate retry must not create duplicate rows"


def test_all_rejected_receipt_proves_no_record_written(es_append):
    app, es, index = es_append
    file = source([("001", "非法数字")])
    with TestClient(app.create_app()) as client:
        op, args = confirmed_args(client, file)
        result = client.post(f"/api/operations/{op}/confirm", **args)
        saved = client.get(f"/api/operations/{op}").json()
        assert result.status_code == 409 and saved["status"] == "failed"
        assert saved["result"]["partialWrite"] is False
        assert (saved["result"]["success"], saved["result"]["failed"], saved["result"]["unconfirmed"]) == (0, 1, 0)
        assert es.count(index=index)["count"] == 0


def test_connection_lost_leaves_only_acknowledged_count(es_append, monkeypatch):
    app, es, index = es_append
    file = source([("001", "1"), ("002", "2"), ("003", "3")])
    real_bulk = importer.streaming_bulk

    def interrupted_after_one(worker, actions, **kw):
        yield from real_bulk(worker, islice(actions, 1), **kw)
        raise ConnectionError("synthetic interrupted transport")

    with TestClient(app.create_app()) as client:
        monkeypatch.setattr(importer, "streaming_bulk", interrupted_after_one)
        op, args = confirmed_args(client, file)
        failed = client.post(f"/api/operations/{op}/confirm", **args)
        receipt = client.get(f"/api/operations/{op}").json()
        assert failed.status_code == 409 and receipt["status"] == "failed", failed.text
        assert receipt["result"]["partialWrite"] is True
        assert (receipt["result"]["success"], receipt["result"]["failed"], receipt["result"]["unconfirmed"]) == (1, 0, 2)
        es.indices.refresh(index=index)
        assert es.count(index=index)["count"] == 1
        monkeypatch.setattr(importer, "streaming_bulk", real_bulk)
        op, args = confirmed_args(client, file)
        recovered = client.post(f"/api/operations/{op}/confirm", **args)
        assert recovered.status_code == 200 and recovered.json()["status"] == "done", recovered.text
        assert es.count(index=index)["count"] == 3
