from __future__ import annotations

import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from terminator import chat_history
from terminator.api.app import app
from terminator.config import settings


@pytest.mark.parametrize("configured, expected", [(0, 120), (275, 275)])
@pytest.mark.parametrize("route", ["chat", "chat/stream"])
def test_model_settings_and_timeout_reach_both_transports(monkeypatch, tmp_path, route, configured, expected):
    live = settings.Settings(_env_file=None, LLM_TIMEOUT_SECONDS=configured,
                             LLM_BASE_URL="https://test.invalid/v1", LLM_MODEL="requested", LLM_API_KEY="stub", LLM_REASONING_EFFORT="low")
    monkeypatch.setattr(settings, "get_settings", lambda: live)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, json={
        "strictModelSelection": True, "modelSelectionProtocol": 3,
    }))
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    captured = []

    def check_model(body):
        assert body["model"] == "requested" and "provider" not in body
        assert body["thinkingLevel"] == "low"

    def post(url, *, json, headers, timeout):
        check_model(json)
        captured.append((json["timeoutSeconds"], timeout, headers["X-Request-ID"], headers["X-DAT-Turn-ID"]))
        return httpx.Response(200, json={
            "content": "ok", "model": "other", "requested_model": "requested",
            "model_fallback": True, "thinking_level": "low",
        })

    async def send(self, request, **kwargs):
        payload = json.loads(request.content)
        check_model(payload)
        captured.append((
            payload["timeoutSeconds"], self.timeout.read, request.headers["X-Request-ID"], request.headers["X-DAT-Turn-ID"],
        ))
        return httpx.Response(200, json={"content": "ok", "done": True})

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(app) as client:
        response = client.post(f"/api/{route}", json={"conversationId": "clock", "text": "hi"})
    assert response.status_code == 200 and response.json()["content"] == "ok"
    if route == "chat":
        reply = response.json()
        assert reply["model_fallback"] is True and reply["requested_model"] == "requested"
        assert reply["model"] == "other" and reply["thinking_level"] == "low"
    request_id = response.headers["X-Request-ID"]
    turn_id = response.headers["X-DAT-Turn-ID"]
    assert re.fullmatch(r"[a-f0-9]{32}", request_id) and re.fullmatch(r"[a-f0-9]{32}", turn_id)
    assert captured == [(expected, expected + 10, request_id, turn_id)]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("phase", ["health", "message"])
def test_sidecar_unavailable_gives_actionable_error(monkeypatch, tmp_path, stream, phase):
    live = settings.Settings(_env_file=None, LLM_BASE_URL="https://test.invalid/v1", LLM_MODEL="demo", LLM_API_KEY="stub")
    monkeypatch.setattr(settings, "get_settings", lambda: live)
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    attempts = []

    def fail(*args, **kwargs):
        attempts.append("request")
        raise httpx.ConnectError("unavailable")

    async def fail_stream(*args, **kwargs):
        fail()

    def ready(*args, **kwargs):
        return httpx.Response(200, json={"strictModelSelection": True, "modelSelectionProtocol": 3})

    monkeypatch.setattr(httpx, "get", fail if phase == "health" else ready)
    monkeypatch.setattr(httpx, "post", fail)
    monkeypatch.setattr(httpx.AsyncClient, "send", fail_stream)
    with TestClient(app) as client:
        path = "/api/chat/stream" if stream else "/api/chat"
        response = client.post(path, json={"conversationId": "offline", "text": "hi"})
    streaming_error = stream and phase == "message"
    assert len(attempts) == (2 if streaming_error else 1)
    assert response.status_code == (200 if streaming_error else 503)
    message = response.json()["error" if streaming_error else "detail"]
    assert "AI 对话服务没有启动，暂时不能对话" in message
    assert "请确认" in message and "管理员" in message
    assert "node server.mjs" not in message
