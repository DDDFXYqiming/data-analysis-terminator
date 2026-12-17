from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _src() -> str:
    if not SERVER.exists():
        pytest.skip("sidecar 不在这个检出里")
    return SERVER.with_name("sessions.mjs").read_text(encoding="utf-8") + SERVER.read_text(encoding="utf-8")


def test_discard_awaits_abort():
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    assert "await session.abort()" in chunk
    assert "await session.waitForIdle" in chunk


def test_discard_disposes_after_idle():
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    assert chunk.index("waitForIdle") < chunk.index("await session.dispose()")


def test_discard_returns_promise():
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    assert "return (async () =>" in chunk
    assert "return Promise.resolve()" in chunk


def test_abort_failures_do_not_block_dispose():
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    assert chunk.count("catch") >= 2


def test_busy_released_after_settle():
    src = _src()
    cleanup = src[src.index("clearTimeout(timer);", src.index("busy.add(conversationId)")):]
    release = cleanup.index("busy.delete(conversationId)")
    wait = cleanup.index("await Promise.race(")
    discard = cleanup.index("discard(entry, true)")
    timeout = cleanup.index("setTimeout(resolve, ABORT_SETTLE_MS)")
    assert wait < discard < timeout < cleanup.index("]);", wait) < release


def test_settle_has_timeout():
    src = _src()
    assert "ABORT_SETTLE_MS" in src
    idx = src.index("ABORT_SETTLE_MS =")
    chunk = src[idx: idx + 200]
    assert "setTimeout" in src[idx - 400: idx + 400] or "PI_SIDECAR_ABORT_SETTLE" in chunk


def test_settle_timeout_is_bounded():
    src = _src()
    idx = src.index("PI_SIDECAR_ABORT_SETTLE")
    line = src[idx: idx + 60]
    assert "3000" in line, f"默认超时不是 3 秒：{line}"


def test_busy_error_explains_it_is_settling():
    src = _src()
    start = src.index("if (busy.has(conversationId))")
    chunk = src[start:src.index("busy.add(conversationId)", start)]
    assert "send(res, 409" in chunk and "收尾" in chunk
    assert 'reason: "busy"' in chunk


def test_completed_path_still_skips_abort():
    src = _src()
    idx = src.index("if (completed) entry.lastUsed = Date.now();")
    chunk = src[idx: idx + 400]
    assert "else {" in chunk


def test_discard_default_still_non_cancelling():
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    assert "if (cancel) {" in chunk
