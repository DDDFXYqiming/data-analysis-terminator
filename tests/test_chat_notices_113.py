from terminator import chat_history


def test_settled_session_notices_survive_history(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    notices = [{"kind": "retry", "state": "recovered", "attempt": 1}]
    chat_history.append_assistant("review", "收到", notices=notices, scope="library")
    row = chat_history.read_history("review")[-1]
    assert row["notices"] == notices


def test_empty_and_legacy_history_need_no_migration(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    chat_history.append_assistant("legacy", "旧回答")
    assert "notices" not in chat_history.read_history("legacy")[-1]


def test_chat_and_stream_record_the_same_final_metadata(tmp_path, monkeypatch):
    import json

    import httpx
    from fastapi.testclient import TestClient

    from terminator.api.app import app
    from terminator.config import settings

    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    live = settings.Settings(_env_file=None, LLM_BASE_URL="https://test.invalid/v1", LLM_MODEL="local/requested", LLM_API_KEY="stub")
    monkeypatch.setattr(settings, "get_settings", lambda: live)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, json={
        "strictModelSelection": True, "modelSelectionProtocol": 3,
    }))
    recovered = {"kind": "retry", "state": "recovered", "attempt": 1}
    compacted = {"kind": "compact", "state": "done", "reason": "threshold", "willRetry": False}
    event = {
        "content": "已完成", "model": "local/actual", "model_fallback": True,
        "thinking_level": "medium", "requested_model": "local/requested", "restarted": True,
        "notices": [
            {"kind": "retry", "state": "waiting", "attempt": 1},
            {"kind": "compact", "state": "running", "reason": "manual"},
            {**recovered, "errorMessage": "private details"},
            {**compacted, "summary": "private summary"},
            {"kind": "unknown"}, None,
        ],
    }

    async def send(self, request, **kwargs):
        return httpx.Response(200, content=json.dumps({"done": True, **event}) + "\n")

    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(200, json=event))
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(app) as client:
        for path, cid in [("/api/chat", "plain"), ("/api/chat/stream", "stream")]:
            res = client.post(path, json={"conversationId": cid, "text": "核对结果", "profile": "mock_library"})
            assert res.status_code == 200
            assert res.json()["model_fallback"] and res.json()["requested_model"] == "local/requested"
            params = {"conversationId": cid, "profile": "mock_library"}
            user, reply = client.get("/api/chat/history", params=params).json()["messages"]
            assert user["turn"] == reply["turn"]
            assert reply["model"] == "local/actual" and reply["thinkingLevel"] == "medium"
            assert reply["modelFallback"] and reply["requestedModel"] == "local/requested"
            assert reply["restarted"] and reply["notices"] == [recovered, compacted]
            assert "private" not in json.dumps(reply)
            params["profile"] = "mock_cafe"
            assert client.get("/api/chat/history", params=params).json()["messages"] == []
