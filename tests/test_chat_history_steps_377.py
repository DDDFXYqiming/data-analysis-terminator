from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
USE_CHAT = ROOT / "web" / "src" / "chat" / "useChat.ts"
TYPES = ROOT / "web" / "src" / "chat" / "types.ts"
PANEL = ROOT / "web" / "src" / "chat" / "ChatPanel.tsx"


def _read(p: Path) -> str:
    if not p.exists():
        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


# ------------------------------------------------------------ 归档而不是丢弃


def test_send_archives_previous_steps():
    src = _read(USE_CHAT)
    idx = src.index('case "send"')
    chunk = src[idx: idx + 1600]
    assert "lastAssistantIndex" in chunk
    assert "steps: state.steps.map" in chunk


def test_send_still_clears_current_steps():
    src = _read(USE_CHAT)
    idx = src.index('case "send"')
    chunk = src[idx: idx + 1600]
    assert "steps: []" in chunk


def test_steps_attached_to_assistant_not_user():
    """挂到最后一条 assistant 消息上。

    挂到用户消息上会让「步骤」出现在提问下面 —— 时间线反着读。
    """
    src = _read(USE_CHAT)
    assert 'messages[i].role === "assistant"' in src or "role === \"assistant\"" in src
    idx = src.index("function lastAssistantIndex")
    chunk = src[idx: idx + 300]
    assert "assistant" in chunk


def test_no_assistant_means_no_archive():
    """还没回复过时返回 -1，步骤不该错挂到用户消息上。"""
    src = _read(USE_CHAT)
    idx = src.index("function lastAssistantIndex")
    chunk = src[idx: idx + 320]
    assert "return -1" in chunk


def test_empty_steps_do_not_attach():
    """没有步骤就不要挂空数组 —— 会渲染出「工具步骤 · 0 次」。"""
    src = _read(USE_CHAT)
    idx = src.index('case "send"')
    chunk = src[idx: idx + 1600]
    assert "state.steps.length" in chunk


# ------------------------------------------------------------------- 类型


def test_message_type_has_steps():
    src = _read(TYPES)
    assert "steps?: {" in src
    assert "stepId" in src and "tool" in src and "state" in src


def test_types_does_not_import_use_chat():
    """types.ts 不该反向依赖 useChat —— 那会成环。

    所以这里用结构化字面量而不是 `ChatStep[]`。
    """
    src = _read(TYPES)
    assert "from \"./useChat\"" not in src


# ------------------------------------------------------------------- 渲染


def test_panel_renders_history_steps():
    src = _read(PANEL)
    assert "m.steps?.length" in src
    assert "chat-msg-steps" in src


def test_history_is_collapsed_by_default():
    """默认收起 —— 展开是「我想核对」，不是每次都需要的。"""
    src = _read(PANEL)
    idx = src.index('className="chat-msg-steps"')
    chunk = src[max(0, idx - 200): idx + 60]
    assert "<details" in chunk
    # <details> 不带 open 属性 = 默认收起
    assert " open=" not in chunk and "open={" not in chunk


def test_history_shows_failure_reason():
    """失败的历史步骤也要带原因 —— 这是回看的主要用途之一。"""
    src = _read(PANEL)
    idx = src.index("m.steps?.length")
    chunk = src[idx: idx + 1800]
    assert "m.steps.map(renderStep)" in chunk
    assert "step.error" in src.split("const renderStep =")[1].split("</li>")[0]
    assert "含失败" in chunk


def test_history_shows_duration():
    src = _read(PANEL)
    idx = src.index("m.steps?.length")
    chunk = src[idx: idx + 1800]
    assert "m.steps.map(renderStep)" in chunk
    assert "step.ms" in src.split("const renderStep =")[1].split("</li>")[0]
