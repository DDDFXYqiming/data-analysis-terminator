from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIDECAR = ROOT / "tools" / "pi-sidecar" / "server.mjs"
PANEL = ROOT / "web" / "src" / "chat" / "ChatPanel.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- #537 sidecar


def test_recycled_ids_are_remembered():
    """TTL 回收要记下 id，否则没法区分「重建」和「首次」。"""
    src = _read(SIDECAR)
    assert "const revived = new Set();" in src
    m = re.search(r"now - entry\.lastUsed > SESSION_TTL_MS\) \{(.*?)\n    \}", src, re.S)
    assert m, "没找到 TTL 回收那段"
    assert "revived.add(id)" in m.group(1), "回收时必须记下 id"


def test_rebuild_is_flagged_but_first_session_is_not():
    """只有「回收过又重建」才算重建；首次对话不该报。"""
    src = _read(SIDECAR)
    assert "entry.restarted = revived.has(conversationId) && !entry.restored;" in src


def test_attached_session_clears_the_flag():
    """接上真会话就清标记 —— 否则之后每轮都冤枉它。"""
    src = _read(SIDECAR)
    m = re.search(r"existing\.lastUsed = Date\.now\(\);(.*?)return existing;", src, re.S)
    assert m, "没找到 existing 命中那段"
    body = m.group(1)
    assert "revived.delete(conversationId)" in body
    assert "existing.restarted = false" in body


def test_get_or_create_still_returns_the_entry():
    """新建分支必须以 `return entry` 收尾。

    我给这条加过 `entry.restarted = ...`，结果把原来的 `return entry;` 挤掉了
    —— 函数返回 undefined，**所有对话全挂**（真机实测：请求直接失败）。这条
    断言就是那次事故的护栏。
    """
    src = _read(SIDECAR)
    m = re.search(r"entry\.restarted = revived\.has\(conversationId\) && !entry\.restored;(.*?)\n\}", src, re.S)
    assert m, "没找到新建分支的收尾"
    assert "return entry;" in m.group(1), "新建分支丢了 `return entry`"


def test_flag_is_emitted_in_done():
    src = _read(SIDECAR)
    assert "...(entry.restarted ? { restarted: true } : {})" in src


def test_badge_only_for_mismatch():
    """正常一轮不显示角标 —— 每句话底下挂个型号是噪音。"""
    src = _read(PANEL)
    assert "<ReplyMeta message={m} />" in src
    body = src.split("function ReplyMeta(", 1)[1].split("export function ChatPanel", 1)[0]
    assert "const outcome = replyStatus(message)" in body
    assert "!message.thinkingLevel && !message.modelFallback && !message.restarted && !outcome" in body
    assert "return null" in body
    assert "message.modelFallback && (" in body
    assert "message.restarted && (" in body
    assert "outcome && " in body
    assert "会话已过期" in body
    assert "实际用" in body


def test_badge_uses_warn_colour_not_error_red():
    """降级/重建不等于失败，用错误红会让人以为对话挂了。"""
    src = _read(CSS)
    m = re.search(r"\.chat-msg-meta-tag \{(.*?)\}", src, re.S)
    assert m, "没找到 `.chat-msg-meta-tag` 样式"
    body = m.group(1)
    assert "--warn" in body
    assert "#b91c1c" not in body, "不该用错误红"
