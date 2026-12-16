from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path


def test_provider_and_nested_model_id_are_preserved():
    root = Path(__file__).resolve().parents[1] / "tools" / "pi-sidecar"
    script = """
import { resolveModel } from './model-selection.mjs';
const selected = resolveModel({model:'private-gateway/team/group/deepseek'}, 'magpie', 'default/model');
const fallback = resolveModel({}, 'local-provider', 'family/default');
console.log(JSON.stringify({selected, fallback}));
"""
    raw = subprocess.check_output(["node", "--input-type=module", "-e", script], cwd=root, text=True)
    result = json.loads(raw)
    assert result["selected"] == {
        "provider": "private-gateway",
        "modelId": "team/group/deepseek",
        "key": "private-gateway/team/group/deepseek",
    }
    assert result["fallback"] == {
        "provider": "local-provider",
        "modelId": "family/default",
        "key": "local-provider/family/default",
    }


def test_bare_requested_model_is_rejected_without_fallback():
    root = Path(__file__).resolve().parents[1] / "tools" / "pi-sidecar"
    script = """
import { ModelSelectionError, resolveModel } from './model-selection.mjs';
try {
  resolveModel({model:'deepseek'});
  console.log(JSON.stringify({rejected:false}));
} catch (error) {
  console.log(JSON.stringify({rejected:error instanceof ModelSelectionError, message:error.message}));
}
"""
    result = json.loads(subprocess.check_output(["node", "--input-type=module", "-e", script], cwd=root, text=True))
    assert result["rejected"] is True
    assert "没有改用其他模型" in result["message"]


def _client_and_module():
    from fastapi.testclient import TestClient

    app_module = importlib.import_module("terminator.api.app")
    return TestClient(app_module.app), app_module


def test_old_sidecar_is_blocked_before_message_or_history(monkeypatch):
    import httpx
    from terminator.config import settings as settings_module

    client, _ = _client_and_module()
    real = settings_module.get_settings()
    monkeypatch.setattr(
        settings_module,
        "get_settings",
        lambda: real.model_copy(update={"pi_chat_model": "demo-provider/group/demo-model", "llm_base_url": ""}),
    )
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, timeout=None: type(
            "OldHealth", (), {
                "status_code": 200,
                "json": staticmethod(lambda: {"ok": True, "model": "legacy/model", "fallbacks": []}),
            }
        )(),
    )
    posted = []
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: posted.append((args, kwargs)))
    conversation = "old-sidecar-162"
    response = client.post("/api/chat", json={"conversationId": conversation, "text": "不会发送"})
    assert response.status_code == 503
    assert "版本过旧" in response.json()["detail"]
    assert posted == []
    history = client.get("/api/chat/history", params={"conversationId": conversation})
    assert history.status_code == 200
    assert history.json()["messages"] == []


def test_old_sidecar_is_blocked_for_stream(monkeypatch):
    import httpx
    from terminator.config import settings as settings_module

    client, _ = _client_and_module()
    real = settings_module.get_settings()
    monkeypatch.setattr(
        settings_module,
        "get_settings",
        lambda: real.model_copy(update={"pi_chat_model": "demo-provider/group/demo-model", "llm_base_url": ""}),
    )
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, timeout=None: type(
            "UnknownHealth", (), {"status_code": 404, "json": staticmethod(lambda: {})}
        )(),
    )
    conversation = "old-stream-162"
    response = client.post("/api/chat/stream", json={"conversationId": conversation, "text": "不会发送"})
    assert response.status_code == 503
    history = client.get("/api/chat/history", params={"conversationId": conversation})
    assert history.json()["messages"] == []
