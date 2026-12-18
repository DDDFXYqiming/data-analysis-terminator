from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from terminator import chat_history
from terminator.api.app import app


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path / "chats")
    return chat_history


def test_append_and_read_roundtrip(store):
    store.append_user("c-1", "【块 · x】\n你好")
    store.append_assistant("c-1", "在的", model="m", modelFallback=True, restarted=True)
    rows = store.read_history("c-1")
    assert [r["role"] for r in rows] == ["user", "assistant"]
    assert rows[0]["text"] == "【块 · x】\n你好"
    assert rows[1]["content"] == "在的"
    assert rows[1]["model"] == "m" and rows[1]["modelFallback"] is True
    assert rows[1]["restarted"] is True
    assert all("at" in r for r in rows)


def test_unknown_conversation_is_empty_not_error(store):
    assert store.read_history("c-nothing") == []


def test_bad_conversation_id_rejected(store):
    with pytest.raises(store.ChatHistoryError):
        store.append_user("../etc/passwd", "x")
    with pytest.raises(store.ChatHistoryError):
        store.read_history("a/b")


def test_corrupt_lines_skipped_not_fatal(store):
    store.append_user("c-2", "第一条")
    p = store._path("c-2")
    with p.open("a", encoding="utf-8") as f:
        f.write("{坏行\n")
    store.append_user("c-2", "第三条")
    rows = store.read_history("c-2")
    assert [r["text"] for r in rows] == ["第一条", "第三条"]


def test_history_endpoint_exists_and_validates(store):
    store.append_user("reader", "最初的问题")
    steps = [{"id": "a", "tool": "list_modules", "state": "done", "ms": 0},
             {"id": "b", "tool": "update_block", "state": "failed", "ms": 77, "error": "小节不存在"}]
    store.record_reply("reader", {"content": "未修改", "toolSteps": steps}, scope="demo", turn="t", trial_receipt=None)
    with TestClient(app) as client:
        result = client.get("/api/chat/history", params={"conversationId": "reader"})
        assert result.status_code == 200
        assert result.json() == {"conversationId": "reader", "messages": store.read_history("reader")}
        assert result.json()["messages"][-1]["steps"] == steps
        assert client.get("/api/chat/history", params={"conversationId": "../invalid"}).status_code == 400
