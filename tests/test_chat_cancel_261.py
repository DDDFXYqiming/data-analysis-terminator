from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "web" / "src" / "api.ts"
USE_CHAT = ROOT / "web" / "src" / "chat" / "useChat.ts"
PANEL = ROOT / "web" / "src" / "chat" / "ChatPanel.tsx"
TYPES = ROOT / "web" / "src" / "chat" / "types.ts"
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _read(p: Path) -> str:
    if not p.exists():
        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- 最上面那层


def test_stream_accepts_signal():
    """`chatWithAIStream` 必须能收 signal —— 不然前端连「主动断开」的入口都没有。"""
    src = _read(API)
    assert "signal?: AbortSignal;" in src


def test_signal_actually_passed_to_fetch():
    src = _read(API)
    start = src.index('fetch("/api/chat/stream"')
    chunk = src[start: start + 700]
    assert "signal: handlers.signal" in chunk, "收了 signal 却没传给 fetch，等于没用"


def test_abort_reported_as_aborted_not_error():
    """取消不是失败 —— 走 onAborted，不走 onError。"""
    src = _read(API)
    assert "onAborted?: () => void;" in src
    # 两处 catch 都要判（fetch 一层、读流一层）
    assert src.count('AbortError') >= 2, "只判了一处：读流那层的 abort 会被漏成「请求失败」"


def test_stream_read_catch_checks_signal():
    """读流那一层的 catch 必须靠 signal 判断，不能只看 error.name。

    不同运行时抛的 name 不一样（有的是 AbortError，有的只是 TypeError），
    `signal.aborted` 才是最可靠的依据。
    """
    src = _read(API)
    idx = src.rindex("读取回复失败")
    chunk = src[max(0, idx - 700): idx]
    assert "handlers.signal?.aborted" in chunk


# ------------------------------------------------------------------ 中间层


def test_use_chat_keeps_abort_controller():
    src = _read(USE_CHAT)
    assert "abortRef" in src
    assert "new AbortController()" in src
    assert "abortRef.current = controller" in src


def test_use_chat_exposes_cancel():
    src = _read(USE_CHAT)
    assert "const cancel = () =>" in src
    assert "abortRef.current?.abort()" in src
    # 要能从返回值拿到
    assert re.search(r"return \{[^}]*cancel", src), "cancel 没有暴露出去"


def test_cancel_clears_handle_on_finish():
    src = _read(USE_CHAT)
    start = src.index("} finally {")
    cleanup = src[start:src.index("  const cancel =",start)]
    assert "if (abortRef.current === controller) abortRef.current = null" in cleanup


def test_aborted_keeps_partial_content():
    src = _read(USE_CHAT)
    start = src.index("onAborted:")
    chunk = src[start: start + 400]
    assert "streamed" in chunk, "取消时没有带上已出的内容"


def test_aborted_status_is_not_error():
    """主动停止用 `stopped`，不用 `error` —— 两者该给不一样的颜色和措辞。"""
    src = _read(USE_CHAT)
    start = src.index("onAborted:")
    callback = src[start:src.index("        },\n      );",start)]
    assert '"stopped"' in callback
    assert '"error"' not in callback


def test_user_stop_posts_control_and_clears_native_queue_before_disconnecting():
    src = _read(USE_CHAT)
    stop = src.split("const cancel = () =>",1)[1].split("  return {",1)[0]
    assert stop.index('changeQueue(conversation,turn,"stop"') < stop.index("current.abort()")
    assert "abortRef.current === current && control.current === turn" in stop
    sidecar = _read(SERVER)
    native = sidecar.split("if (explicitlyStopped) return;",1)[1].split("} };",1)[0]
    assert native.index("entry.session.clearQueue()") < native.index("controller.abort(")
    assert "entry.session.abort()" in native
    assert "live.id !== controlId" in sidecar
    assert '{ settled: true, aborted: true, userStopped: true }' in sidecar


# ------------------------------------------------------------------ 界面层


def test_panel_has_stop_button():
    src = _read(PANEL)
    assert "onStop" in src
    assert "停止" in src
    assert "StopOutlined" in src


def test_stop_replaces_send_not_side_by_side():
    """两个按钮不同时出现：等结果时只有一个动作有意义。"""
    src = _read(PANEL)
    assert "busy && onStop ?" in src


def test_stopped_tag_is_separate_from_error_tag():
    types = _read(TYPES)
    assert '"stopped"' in types
    panel = _read(PANEL)
    assert "chat-msg-stopped-tag" in panel
    assert "chat-msg-error-tag" in panel


def test_app_wires_cancel():
    app = _read(ROOT / "web" / "src" / "App.tsx")
    assert "onStop={chat.cancel}" in app


# ------------------------------------------------------- 底层确实会 abort


def test_sidecar_aborts_session_on_disconnect():
    """后端断开 → sidecar 丢弃会话并 abort。这条原本就有，钉住别被改坏。"""
    src = _read(SERVER)
    assert "discard(entry, true)" in src
    assert "session.abort()" in src


def test_sidecar_abort_only_when_not_completed():
    src = _read(SERVER)
    idx = src.index("if (completed) entry.lastUsed = Date.now();")
    chunk = src[idx: idx + 120]
    assert "else" in chunk, "completed 为真时应当跳过 abort 分支"
    # else 分支里才是 discard(entry, true)
    after = src[idx: idx + 900]
    assert "discard(entry, true)" in after
