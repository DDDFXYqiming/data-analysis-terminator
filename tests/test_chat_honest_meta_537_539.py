"""界面别在「模型降级」和「会话失忆」时骗人（#539 / #537）。

## 两条同一个病

后端把事实都算好了、也发出来了，前端**没有用** —— 于是用户看到的是一个与
实际不符的界面：

- **#539**：请求的模型不可用、实际换了别的，`done` 里带着 `model` 和
  `model_fallback` / `requested_model`。`api.ts` 甚至已经把它们解析进
  `onDone`，但 `useChat` 的 `onDone` 只取 `final.content`，其余全丢。
  回答变差时用户只能怪「AI 笨」。

- **#537**：会话空闲 30 分钟被 `SESSION_TTL_MS` 回收，`getOrCreate` 会
  **静默新建**一个。界面上旧消息还挂着，模型其实已经不记得了，接着问只会
  得到莫名其妙的回答。

## 改法

- sidecar：被 TTL 回收过的 id 记进 `revived`；重建会话时标 `restarted`，
  并在 `done` 里下发。接上真会话时清掉标记，免得之后每轮都冤枉它。
- 前端：`reply()` 能带 meta；`ChatMessage` 加四个字段；气泡在**与预期不符**
  时才显示角标（降级 / 重建），正常一轮什么都不显示。

## 实机验证

**假 sidecar 三场景**（真实前端 + 真实 HTTP，`mock_library`，5291）：

| 场景 | `.chat-msg-meta` | 内容 |
|---|---|---|
| 正常 | 0 | —— |
| 降级 | 1 | 「实际用 magpie/opencode-go/deepseek-v4.1-flash（请求的 magpie/some-broken-model 不可用）」 |
| 重建 | 1 | 「会话已过期，模型不记得之前的对话」 |

**真实 sidecar 走 TTL=60s 真路径**（不是假事件）：

```
第一轮（首次会话）      -> 无 restarted        ✓
等 140s（TTL + 回收扫描） -> "restarted":true    ✓
紧接着下一轮            -> 无 restarted        ✓（不误报）
```
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIDECAR = ROOT / "tools" / "pi-sidecar" / "server.mjs"
USE_CHAT = ROOT / "web" / "src" / "chat" / "useChat.ts"
TYPES = ROOT / "web" / "src" / "chat" / "types.ts"
API = ROOT / "web" / "src" / "api.ts"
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


def test_legacy_fallback_flag_still_forwarded():
    src = _read(ROOT / "src" / "terminator" / "api" / "app.py")
    assert 'if data.get("model_fallback"):' in src
    assert 'out["model_fallback"] = True' in src
    assert 'out["requested_model"]' in src


# ------------------------------------------------------------------ #539 前端


def test_message_carries_the_facts():
    """消息上要有地方存这四个字段。"""
    src = _read(TYPES)
    for field in ("model?", "modelFallback?", "requestedModel?", "restarted?"):
        assert field in src, f"`ChatMessage` 缺 `{field}`"


def test_reply_accepts_meta():
    src = _read(USE_CHAT)
    assert 'Pick<ChatMessage, "model" | "thinkingLevel" | "modelFallback" | "requestedModel" | "restarted">' in src


def test_ondone_forwards_the_facts_instead_of_dropping_them():
    """原来只取 `final.content`，其余全丢 —— 这就是 #539。"""
    src = _read(USE_CHAT)
    # onDone 还可能先记录试跑回执；只在成功回复的元数据实参中找这些字段。
    callback = re.search(r"onDone:\s*\(final\)\s*=>\s*\{(.*?)\},\s*onError:", src, re.S)
    assert callback
    reply = re.search(r'reply\(.*?,\s*"ok",\s*\{(.*?)\}\s*\)', callback.group(1), re.S)
    assert reply
    for field in ("thinkingLevel", "model", "modelFallback", "requestedModel", "restarted"):
        assert re.search(rf"\b{field}:\s*final\.{field}\b", reply.group(1)), field


def test_api_parses_restarted():
    """sidecar 发了 `restarted`，`api.ts` 得解析出来。"""
    src = _read(API)
    assert "restarted: Boolean(obj.restarted)" in src
    assert "restarted?: boolean;" in src


def test_badge_only_for_mismatch():
    """正常一轮不显示角标 —— 每句话底下挂个型号是噪音。"""
    src = _read(PANEL)
    m = re.search(r"\{\(m\.thinkingLevel \|\| m\.modelFallback \|\| m\.restarted\) && \((.*?)\n                \)\}", src, re.S)
    assert m, "没找到角标渲染条件"
    body = m.group(1)
    assert "m.modelFallback && (" in body
    assert "m.restarted && (" in body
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
