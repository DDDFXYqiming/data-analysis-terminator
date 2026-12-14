"""对话按会话落盘（issue #536）的合同与存储行为。

## 为什么

刷新页面即失忆：会话 ID 每次挂载都是新的（`newConversation()`），
消息只活在前端 reducer 内存里。改法：
- ID 落 localStorage，跨刷新认回同一段会话；
- 消息由 API 侧按会话落盘（JSONL），前端刷新后回读水合。
"""

from __future__ import annotations

import importlib
import re

import pytest

chat_history = importlib.import_module("terminator.chat_history")


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path / "chats")
    return chat_history


# ------------------------------------------------------------ 存储行为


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
    """conversationId 进文件名，必须挡住路径穿越。"""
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


# ------------------------------------------------------ 接线合同（代码面）


def test_stream_tees_both_roles():
    src = (chat_history.REPO_ROOT / "src" / "terminator" / "api" / "app.py").read_text(
        encoding="utf-8"
    )
    assert "append_user(req.conversationId, req.text)" in src
    assert 'evt.get("done")' in src and "append_assistant(" in src


def test_history_endpoint_exists_and_validates():
    src = (chat_history.REPO_ROOT / "src" / "terminator" / "api" / "app.py").read_text(
        encoding="utf-8"
    )
    assert '@app.get("/api/chat/history")' in src
    assert "read_history(conversationId)" in src


def test_frontend_restores_on_mount():
    root = chat_history.REPO_ROOT
    uc = (root / "web" / "src" / "chat" / "useChat.ts").read_text(encoding="utf-8")
    api = (root / "web" / "src" / "api.ts").read_text(encoding="utf-8")
    assert "terminator.chat.conversation" in uc, "会话 ID 必须落 localStorage"
    assert "savedConversation()" in uc, "挂载用存下的 ID，不再 newConversation()"
    assert 'type: "hydrate"' in uc
    assert "fetchChatHistory" in api and "fetchChatHistory(conversation)" in uc
    # reset 走新会话并落盘
    assert re.search(r"active\.current = newConversation\(\);\s*\n\s*saveConversation\(", uc)
