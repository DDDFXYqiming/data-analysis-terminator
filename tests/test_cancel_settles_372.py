from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _src() -> str:
    if not SERVER.exists():
        pytest.skip("sidecar 不在这个检出里")
    return SERVER.read_text(encoding="utf-8")


# ------------------------------------------------------------ discard 要等


def test_discard_awaits_abort():
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    assert "await session.abort()" in chunk
    assert "await session.waitForIdle" in chunk


def test_discard_disposes_after_idle():
    """dispose 要在 waitForIdle 之后 —— 反过来的话工具还在后台跑就被拆了。"""
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    assert chunk.index("waitForIdle") < chunk.index("await session.dispose()")


def test_discard_returns_promise():
    """返回 Promise，调用方才能 await 它。"""
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    assert "return (async () =>" in chunk
    assert "return Promise.resolve()" in chunk


def test_abort_failures_do_not_block_dispose():
    """abort 抛错也要继续 dispose —— 不然会话泄漏。"""
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    # abort 的 catch 之后仍有 waitForIdle / dispose
    assert chunk.count("catch") >= 2


# ------------------------------------------------------- busy 释放顺序


def test_busy_released_after_settle():
    src = _src()
    cleanup = src[src.index("clearTimeout(timer);", src.index("busy.add(conversationId)")):]
    release = cleanup.index("busy.delete(conversationId)")
    wait = cleanup.index("await Promise.race(")
    discard = cleanup.index("discard(entry, true)")
    timeout = cleanup.index("setTimeout(resolve, ABORT_SETTLE_MS)")
    assert wait < discard < timeout < cleanup.index("]);", wait) < release


def test_settle_has_timeout():
    """waitForIdle 卡住时不能永久锁死会话 —— 必须有上限。"""
    src = _src()
    assert "ABORT_SETTLE_MS" in src
    idx = src.index("ABORT_SETTLE_MS =")
    chunk = src[idx: idx + 200]
    assert "setTimeout" in src[idx - 400: idx + 400] or "PI_SIDECAR_ABORT_SETTLE" in chunk


def test_settle_timeout_is_bounded():
    """上限要小 —— 用户等不了几十秒。"""
    src = _src()
    idx = src.index("PI_SIDECAR_ABORT_SETTLE")
    line = src[idx: idx + 60]
    assert "3000" in line, f"默认超时不是 3 秒：{line}"


# ------------------------------------------------------------ 409 措辞


def test_busy_error_explains_it_is_settling():
    """停过之后收到 409 的用户需要知道「在收尾」，不是「停止没生效」。"""
    src = _src()
    # 队列控制也会返回 409，限定到会话仍忙的分支。
    start = src.index("if (busy.has(conversationId))")
    chunk = src[start:src.index("busy.add(conversationId)", start)]
    assert "send(res, 409" in chunk and "收尾" in chunk
    assert 'reason: "busy"' in chunk


# ---------------------------------------------------- 不改变正常完成路径


def test_completed_path_still_skips_abort():
    """正常跑完不该 abort —— 那会白扔一次会话。"""
    src = _src()
    idx = src.index("if (completed) entry.lastUsed = Date.now();")
    chunk = src[idx: idx + 400]
    assert "else {" in chunk


def test_discard_default_still_non_cancelling():
    """`discard(entry)`（TTL 回收、换模型重建）仍是只 dispose，不 abort。"""
    src = _src()
    idx = src.index("function discard(entry, cancel = false)")
    chunk = src[idx: idx + 1800]
    assert "if (cancel) {" in chunk
