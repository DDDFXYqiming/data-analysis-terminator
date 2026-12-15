from __future__ import annotations

import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from terminator import chat_history
from terminator.api.app import app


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


def test_history_endpoint_exists_and_validates(store):
    store.append_user("reader", "最初的问题")
    with TestClient(app) as client:
        result = client.get("/api/chat/history", params={"conversationId": "reader"})
        assert result.status_code == 200
        assert result.json() == {"conversationId": "reader", "messages": store.read_history("reader")}
        assert client.get("/api/chat/history", params={"conversationId": "../invalid"}).status_code == 400


@pytest.mark.parametrize("target", [
    "web/test/chat-state.test.mjs",
    "tools/pi-sidecar/test/turn-context.test.mjs",
    "tools/pi-sidecar/test/tool-visibility.test.mjs",
])
def test_chat_node_regressions(target):
    node = shutil.which("node")
    if not node:
        pytest.skip("对话行为测试需要 Node.js")
    script = chat_history.REPO_ROOT / target
    flags = []
    if target.startswith("web/"):
        supports_ts = subprocess.check_output(
            [node, "-p", "process.allowedNodeEnvironmentFlags.has('--experimental-strip-types')"],
            text=True, timeout=10,
        )
        if supports_ts.strip() != "true":
            pytest.skip("前端对话测试需要支持 TypeScript 的 Node.js")
        flags.append("--experimental-strip-types")
    elif not (script.parents[1] / "node_modules/@earendil-works/pi-coding-agent").is_dir():
        pytest.skip("需先安装 tools/pi-sidecar 依赖")
    subprocess.run([node, *flags, "--test", str(script)], check=True, timeout=110)
