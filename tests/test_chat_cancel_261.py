from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "web" / "src" / "api.ts"
USE_CHAT = ROOT / "web" / "src" / "chat" / "useChat.ts"
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _read(p: Path) -> str:
    if not p.exists():
        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def test_stream_accepts_signal():
    src = _read(API)
    assert "signal?: AbortSignal;" in src


def test_signal_actually_passed_to_fetch():
    src = _read(API)
    start = src.index('fetch("/api/chat/stream"')
    chunk = src[start: start + 700]
    assert "signal: handlers.signal" in chunk, "收了 signal 却没传给 fetch，等于没用"


def test_abort_reported_as_aborted_not_error():
    src = _read(API)
    assert "onAborted?: () => void;" in src
    assert src.count('AbortError') >= 2, "只判了一处：读流那层的 abort 会被漏成「请求失败」"


def test_stream_read_catch_checks_signal():
    src = _read(API)
    idx = src.rindex("读取回复失败")
    chunk = src[max(0, idx - 700): idx]
    assert "handlers.signal?.aborted" in chunk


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
