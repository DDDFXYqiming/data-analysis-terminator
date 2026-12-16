from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from terminator.api.app import app
from terminator.api.model_service import ModelTurn
from terminator.config import settings


def configuration(**values):
    options = {
        "LLM_BASE_URL": "https://mock.invalid/root/v1/",
        "LLM_API_KEY": "example-only",
        "LLM_PROTOCOL": "openai-chat",
        "LLM_MODEL": "team/group/deepseek",
        "LLM_AUTH_TYPE": "bearer",
        "LLM_REASONING_EFFORT": "off",
    }
    return settings.Settings(_env_file=None, **{**options, **values})


@pytest.mark.parametrize(("protocol", "path", "header", "expected", "effort"), [
    ("openai-chat", "chat/completions", "Authorization", "Bearer example-only", {"thinking": {"type": "disabled"}}),
    ("openai-responses", "responses", "X-Server-Param", "example-only", {"reasoning": {"effort": "none"}}),
    ("anthropic-messages", "messages", "x-api-key", "example-only", {"thinking": {"type": "disabled"}}),
])
def test_report_and_chat_use_the_same_connection(monkeypatch, protocol, path, header, expected, effort):
    record = []

    def receive(req):
        body = json.loads(req.content)
        record.append((str(req.url), req.headers[header], body["model"]))
        assert all(body.get(k) == v for k, v in effort.items())
        if body.get("stream"):
            return httpx.Response(200, text="data: [DONE]\n\n", headers={"content-type": "text/event-stream"})
        return httpx.Response(200, request=req, json={
            "choices": [{"message": {"content": "ok"}}],
            "output": [{"content": [{"type": "output_text", "text": "ok"}]}],
            "content": [{"type": "text", "text": "ok"}],
        })

    async def send(self, req, **kwargs):
        return receive(req)

    monkeypatch.setattr(httpx, "post", lambda url, headers, json, **kw: receive(httpx.Request("POST", url, headers=headers, json=json)))
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    turn = ModelTurn(configuration(
        LLM_PROTOCOL=protocol, LLM_AUTH_TYPE="x-server-param" if header == "X-Server-Param" else "bearer",
    ))
    assert turn.client.chat("test") == "ok"
    payload = turn.selection()
    route = "/internal/model/v1/" + path
    body = {"model": payload["model"], "stream": True}
    with TestClient(app) as api, turn.authorize(payload):
        headers = {"Authorization": "Bearer " + payload["modelToken"]}
        assert api.post(route, json=body).status_code == 403
        assert api.post(route + "/extra", json=body, headers=headers).status_code == 403
        assert api.post(route, json={**body, "model": "other"}, headers=headers).status_code == 400
        assert api.post(route, json=body, headers=headers).text == "data: [DONE]\n\n"
        assert record == [("https://mock.invalid/root/v1/" + path, expected, payload["model"])] * 2
    assert "modelToken" not in payload


def test_discovery_uses_the_edited_credentials_without_leaking_or_switching(monkeypatch):
    live = configuration()
    monkeypatch.setattr(settings, "get_settings", lambda: live)
    calls = []

    def catalog(url, headers, **kw):
        calls.append((url, headers.get("X-Server-Param")))
        return httpx.Response(200, request=httpx.Request("GET", url), json={
            "data": [{"id": "custom"}, {"id": "family/name"}, {"id": "custom"}, {"id": "new-only"}, {"missing": 0}],
        })

    monkeypatch.setattr(httpx, "get", catalog)
    values = {"LLM_BASE_URL": "https://next.invalid/v1", "LLM_AUTH_TYPE": "x-server-param"}
    with TestClient(app) as client:
        data = {"kind": "models", "settings": values}
        assert client.post("/api/settings/test-connection", json=data).status_code == 400 and not calls
        values["LLM_API_KEY"] = "new-only"
        response = client.post("/api/settings/test-connection", json=data)
        assert response.json()["models"] == ["custom", "family/name"]
        assert calls == [("https://next.invalid/v1/models", "new-only")]
        assert settings.get_settings() is live
        assert "new-only" not in response.text


def test_legacy_pi_environment_cannot_replace_missing_dat_configuration(monkeypatch):
    monkeypatch.setenv("PI_CHAT_MODEL", "local/other")
    monkeypatch.setattr(settings, "get_settings", lambda: configuration(LLM_MODEL=""))
    with TestClient(app) as client:
        response = client.post("/api/chat/stream", json={"conversationId": "missing", "text": "test"})
        assert response.status_code == 400
        assert "模型名" in response.json()["detail"] and "Pi" not in response.text
