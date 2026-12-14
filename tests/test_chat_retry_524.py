from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "web" / "src" / "chat" / "ChatPanel.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def _retry_fn(src: str) -> str:
    m = re.search(r"const retry = \(\) => \{(.*?)\n  \};", src, re.S)
    assert m, "没找到 `const retry = () => {...}` —— 这段可能被重构了，先确认"
    return m.group(1)


# ------------------------------------------------------------------ 核心行为


def test_retry_sends_the_original_text_unchanged():
    """重试 = 原样重发，不加前缀、不改字。

    这是它和 `resume` 的分界线：`resume` 明确加一段前缀，让模型先核对
    草稿再动手；重试是同一个请求再来一次。
    """
    body = _retry_fn(_read(PANEL))
    assert "onSend(interrupted.content)" in body, (
        "重试要直接 `onSend(interrupted.content)` —— 不要先包一层前缀"
    )
    assert "prefix" not in body, "重试不该引入前缀"


def test_retry_restores_the_reference():
    body = _retry_fn(_read(PANEL))
    assert 'onReference(interrupted.reference ?? "none")' in body


def test_retry_is_blocked_while_busy():
    """正在跑的时候不能再点 —— 否则会并发两轮。"""
    body = _retry_fn(_read(PANEL))
    assert "busy" in body
    assert "return" in body


def test_retry_requires_a_user_message():
    """`interrupted` 必须是用户消息，否则拿不到要重发的原文。"""
    body = _retry_fn(_read(PANEL))
    assert 'interrupted?.role !== "user"' in body


# ---------------------------------------------------------------- 按钮位置


def test_button_lives_on_the_error_bubble():
    src = _read(PANEL)
    idx = src.index('className="chat-msg-error-tag"')
    chunk = src[idx: idx + 1600]
    assert 'className="chat-retry"' in chunk, "重试按钮要挂在 .chat-msg-error-tag 里面"
    assert "重试" in chunk


def test_only_the_latest_error_is_retryable():
    """历史里的旧错误不该还能点。"""
    src = _read(PANEL)
    idx = src.index('className="chat-msg-error-tag"')
    chunk = src[idx: idx + 1600]
    assert "m === messages[messages.length - 1]" in chunk, (
        "只对最后一条错误给重试 —— 旧错误的上下文早过去了"
    )


def test_resume_still_exists_and_keeps_its_prefix():
    src = _read(PANEL)
    assert "const resume = () =>" in src
    idx = src.index("const resume = () =>")
    chunk = src[idx: idx + 700]
    assert "请先核对当前草稿和操作回执" in chunk


# -------------------------------------------------------------------- 样式


def test_error_tag_lays_out_horizontally():
    """「出错了」和「重试」要横排 —— 竖排会把按钮挤到下一行。"""
    text = _read(CSS)
    m = re.search(r"\.chat-msg-error-tag\s*\{(.*?)\}", text, re.S)
    assert m, "没找到 `.chat-msg-error-tag` 的样式块"
    block = m.group(1)
    assert "display: flex" in block
    assert "align-items: center" in block
