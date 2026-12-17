import importlib
import json
from collections import OrderedDict
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from terminator import chat_history
from terminator.api import modules, trial_context
from terminator.config import settings

api = importlib.import_module("terminator.api.app")
METRIC = {"id": "branches", "module": "terms_distribution", "field": "branch", "size": 2}
TOTAL = {"id": "loans", "module": "count_total"}


@pytest.fixture
def editor(tmp_path, monkeypatch):
    profile = tmp_path / "library"
    profile.mkdir()
    data = {
        "target_month": "2026-06", "month_field": "month",
        "required_fields": ["branch", "category", "amount"],
        "field_types": {"branch": "keyword", "category": "keyword", "amount": "float"},
    }
    for part, content in [("data", data), ("metrics", {"metrics": [METRIC, TOTAL]}), ("report", {})]:
        (profile / f"{part}.json").write_text(json.dumps(content), encoding="utf-8")
    monkeypatch.setattr(api, "PROFILES_DIR", tmp_path)
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path / "chats")
    monkeypatch.setattr(trial_context, "_trials", OrderedDict())
    live = settings.Settings(_env_file=None, ES_INDEX="default_loans", ES_URL="http://localhost:9200",
                             LLM_BASE_URL="https://test.invalid/v1", LLM_MODEL="name", LLM_API_KEY="stub")
    monkeypatch.setattr(settings, "get_settings", lambda: live)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, json={
        "strictModelSelection": True, "modelSelectionProtocol": 3,
    }))
    seen = []

    def preview(profile, metric, **kwargs):
        if metric["module"] == "count_total":
            return {"id": metric["id"], "total": 20}
        return {
            "id": metric["id"], "total": 20,
            "items": [{"key": "A", "count": 8}, {"key": "B", "count": 7}],
            "_preview_coverage": {"other": 5, "error": 0},
        }

    def post(url, *, json, timeout, headers=None):
        seen.append(json)
        return httpx.Response(200, json={"content": "ok"})

    async def send(self, request, **kwargs):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"content": "ok", "done": True})

    monkeypatch.setattr(modules, "run_metric_preview", preview)
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(api.create_app()) as client:
        yield client, seen, live


def preview(client, metric=METRIC):
    response = client.post("/api/metrics/preview", json={
        "profile": "library", "metric": metric, "trialFor": "reader",
    })
    assert response.status_code == 200
    return response.json()


def ask(editor, token, *, route="chat", metric="branches", **changes):
    client, seen, _ = editor
    body = {
        "profile": "library", "conversationId": "reader", "text": "统计结果",
        "context": {"blockMetric": metric, "trialId": token, "trialSummary": {"recordCount": 999}},
        **changes,
    }
    response = client.post(f"/api/{route}", json=body)
    assert response.status_code == 200 and response.json()["content"] == "ok"
    context = seen[-1]["context"]
    assert "trialId" not in context
    return context.get("trialSummary")


@pytest.mark.parametrize("route", ["chat", "chat/stream"])
def test_current_trial_only_sends_selected_summary(editor, route):
    client, _, _ = editor
    result = preview(client, {**METRIC, "field": "category"})
    assert "_preview_coverage" not in result["data"]
    token = result["trialId"]
    summary = ask(editor, token, route=route)
    assert summary == {
        "metric": "branches", "module": "terms_distribution", "month": "2026-06", "monthField": "month",
        "recordCount": 20, "field": "category", "limit": 2, "filtered": False, "returned": 2,
        "complete": False, "countsExact": True, "firstReturned": {"key": "A", "count": 8},
    }
    assert ask(editor, None, route=route) is None
    for args in [{"conversationId": "other"}, {"profile": "cafe"}, {"metric": "loans"}]:
        assert ask(editor, token, route=route, **args) == {"expired": True}


@pytest.mark.parametrize("change", [{"field": "unlisted"}, {"field": "amount"}, {"size": 10}])
def test_unsaved_fields_outside_group_choices_cannot_be_shared(editor, change):
    result = preview(editor[0], {**METRIC, **change})
    assert not result["mock"] and result["data"]["total"] == 20
    assert not result.get("trialId")


@pytest.mark.parametrize("key,value", [("es_url", "http://localhost:9201"), ("es_index", "other_loans"), ("es_user", "new-reader")])
def test_changed_data_source_expires_reference(editor, key, value):
    client, _, live = editor
    token = preview(client, TOTAL)["trialId"]
    assert ask(editor, token, metric="loans")["recordCount"] == 20
    setattr(live, key, value)
    assert ask(editor, token, metric="loans") == {"expired": True}


def test_changed_metric_expires_reference(editor, tmp_path):
    token = preview(editor[0])["trialId"]
    (tmp_path / "library/metrics.json").write_text(json.dumps({"metrics": [{**METRIC, "size": 4}]}))
    assert ask(editor, token) == {"expired": True}


def test_default_index_change_keeps_explicit_index_valid(editor, tmp_path):
    client, _, live = editor
    path = tmp_path / "library/data.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**config, "es_index": "library_loans"}), encoding="utf-8")
    token = preview(client, TOTAL)["trialId"]
    live.es_index = "other_default"
    assert ask(editor, token, metric="loans")["recordCount"] == 20


def test_trial_cannot_be_reused_after_fifteen_minutes(editor, monkeypatch):
    now = 10
    monkeypatch.setattr(trial_context, "time", SimpleNamespace(monotonic=lambda: now))
    token = preview(editor[0])["trialId"]
    now += 899
    assert ask(editor, token)["recordCount"] == 20
    now += 1
    assert ask(editor, token) == {"expired": True}


def test_preview_fallback_has_no_shareable_reference(editor, monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("无法读取统计结果")

    monkeypatch.setattr(modules, "run_metric_preview", unavailable)
    result = preview(editor[0])
    assert result["mock"] is True and not result.get("trialId")


def test_stream_history_keeps_dialogue_without_trial_payload(editor):
    client, _, _ = editor
    token = preview(client)["trialId"]
    assert ask(editor, token, route="chat/stream")["recordCount"] == 20
    history = client.get("/api/chat/history", params={"conversationId": "reader"}).json()
    user, assistant = history["messages"]
    assert user["role"] == "user" and user["text"] == "统计结果"
    assert assistant["role"] == "assistant" and assistant["content"] == "ok"
    raw = json.dumps(history)
    assert all(value not in raw for value in (token, "trialSummary", "recordCount", "firstReturned"))


@pytest.mark.parametrize("route", ["chat", "chat/stream"])
def test_chat_receipt_only_attaches_after_confirmed_current_trial(editor, route, monkeypatch):
    client, _, _ = editor
    token = preview(client)["trialId"]
    body = {
        "profile": "library", "conversationId": "reader", "text": "统计结果",
        "context": {"blockMetric": "branches", "trialId": token},
    }
    attached = client.post(f"/api/{route}", json=body)
    assert attached.status_code == 200
    assert attached.json()["trialReceipt"] == {"status": "attached"}

    monkeypatch.setattr(
        trial_context, "time",
        SimpleNamespace(monotonic=lambda: trial_context._trials[token].expires + 1),
    )
    expired = client.post(f"/api/{route}", json=body)
    assert expired.status_code == 200
    assert expired.json()["trialReceipt"] == {"status": "not_attached", "reason": "expired"}

    history = client.get("/api/chat/history", params={"conversationId": "reader"}).json()
    assistants = [row for row in history["messages"] if row["role"] == "assistant"]
    assert assistants[0]["trialReceipt"] == {"status": "attached"}
    assert assistants[1]["trialReceipt"] == {"status": "not_attached", "reason": "expired"}
    assert token not in json.dumps(history)


@pytest.mark.parametrize("route", ["chat", "chat/stream"])
def test_chat_receipt_distinguishes_rejection_and_missing_reference(editor, route):
    client, _, _ = editor
    result = preview(client)
    token = result["trialId"]
    cases = [
        ({"trialId": "unknown", "blockMetric": "branches"}, {"conversationId": "reader"}, "expired"),
        ({"trialId": token, "blockMetric": "branches"}, {"conversationId": "other"}, "mismatch"),
        ({"trialId": token, "blockMetric": "loans"}, {"conversationId": "reader"}, "mismatch"),
        ({"trialId": 7, "blockMetric": "branches"}, {"conversationId": "reader"}, "invalid"),
        ({"blockMetric": "branches"}, {"conversationId": "reader"}, None),
    ]
    for context, extra, reason in cases:
        response = client.post(f"/api/{route}", json={
            "profile": "library", "text": "统计结果", "context": context, **extra,
        })
        assert response.status_code == 200
        receipt = response.json().get("trialReceipt")
        assert receipt == ({"status": "not_attached", "reason": reason} if reason else None)
