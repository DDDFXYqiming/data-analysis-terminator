from __future__ import annotations

import importlib
import pytest


@pytest.mark.parametrize("name", ["deepseek", "group/deepseek", "private-gateway/team/group/deepseek"])
def test_dat_model_is_the_only_source(monkeypatch, tmp_path, name):
    from terminator import chat_history
    from terminator.config import settings
    import httpx

    monkeypatch.setenv("PI_CHAT_MODEL", "user/unrelated")
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    live = settings.Settings(_env_file=None, LLM_BASE_URL="https://example.invalid/v1",
                             LLM_MODEL=name, LLM_API_KEY="private-credential")
    monkeypatch.setattr(settings, "get_settings", lambda: live)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, json={
        "strictModelSelection": True, "modelSelectionProtocol": 3,
    }))
    seen = []

    def sidecar(url, *, json, **kwargs):
        seen.append(dict(json))
        return httpx.Response(200, json={"content": "ok", "model": name})

    monkeypatch.setattr(httpx, "post", sidecar)
    client, app = _client_and_module()
    response = client.post("/api/chat", json={"conversationId": "new", "text": "hello"})
    assert response.status_code == 200 and response.json()["model"] == name
    request, = seen
    assert request["model"] == name and request["protocol"] == "openai-chat"
    assert "private-credential" not in repr(request) and "example.invalid" not in repr(request)
    assert request["modelToken"] not in response.text
    assert request["modelToken"] not in client.get("/api/chat/history?conversationId=new").text
    assert client.post("/internal/model/v1/chat/completions", headers={
        "authorization": "Bearer " + request["modelToken"],
    }, json={"model": name, "stream": True}).status_code == 403
    assert "PI_CHAT_MODEL" not in client.get("/api/settings").text


def _client_and_module():
    from fastapi.testclient import TestClient

    app_module = importlib.import_module("terminator.api.app")
    return TestClient(app_module.app), app_module


def test_old_sidecar_is_blocked_before_message_or_history(monkeypatch):
    import httpx
    from terminator.config import settings as settings_module

    client, _ = _client_and_module()
    real = settings_module.Settings(_env_file=None, LLM_BASE_URL="https://example.invalid/v1",
                                    LLM_MODEL="bare-id", LLM_API_KEY="stub")
    monkeypatch.setattr(
        settings_module,
        "get_settings",
        lambda: real,
    )
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, timeout=None: type(
            "OldHealth", (), {
                "status_code": 200,
                "json": staticmethod(lambda: {"ok": True, "strictModelSelection": True, "modelSelectionProtocol": 2}),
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
    real = settings_module.Settings(_env_file=None, LLM_BASE_URL="https://example.invalid/v1",
                                    LLM_MODEL="bare-id", LLM_API_KEY="stub")
    monkeypatch.setattr(
        settings_module,
        "get_settings",
        lambda: real,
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
