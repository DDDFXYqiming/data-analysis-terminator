from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIDECAR = ROOT / "tools" / "pi-sidecar" / "sessions.mjs"
CSS = ROOT / "web" / "src" / "chat" / "ChatPanel.css"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def test_recycled_ids_are_remembered():
    src = _read(SIDECAR)
    assert "const revived = new Set();" in src
    m = re.search(r"now - entry\.lastUsed > SESSION_TTL_MS\) \{(.*?)\n    \}", src, re.S)
    assert m, "没找到 TTL 回收那段"
    assert "revived.add(id)" in m.group(1), "回收时必须记下 id"


def test_rebuild_is_flagged_but_first_session_is_not():
    src = _read(SIDECAR)
    assert "entry.restarted = revived.has(conversationId) && !entry.restored;" in src


def test_attached_session_clears_the_flag():
    src = _read(SIDECAR)
    m = re.search(r"existing\.lastUsed = Date\.now\(\);(.*?)return existing;", src, re.S)
    assert m, "没找到 existing 命中那段"
    body = m.group(1)
    assert "revived.delete(conversationId)" in body
    assert "existing.restarted = false" in body


def test_get_or_create_still_returns_the_entry():
    src = _read(SIDECAR)
    m = re.search(r"entry\.restarted = revived\.has\(conversationId\) && !entry\.restored;(.*?)\n\}", src, re.S)
    assert m, "没找到新建分支的收尾"
    assert "return entry;" in m.group(1), "新建分支丢了 `return entry`"


def test_flag_is_emitted_in_done():
    src = _read(SIDECAR.with_name("server.mjs"))
    assert "...(entry.restarted ? { restarted: true } : {})" in src


def test_badge_uses_warn_colour_not_error_red():
    src = _read(CSS)
    m = re.search(r"\.chat-msg-meta-tag \{(.*?)\}", src, re.S)
    assert m, "没找到 `.chat-msg-meta-tag` 样式"
    body = m.group(1)
    assert "--warn" in body
    assert "#b91c1c" not in body, "不该用错误红"
