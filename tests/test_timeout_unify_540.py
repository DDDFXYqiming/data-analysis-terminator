"""超时口径统一 + 断流自动重试一次（issue #540）。

## 现象

sidecar 的执行计时器默认 90 秒（`PI_SIDECAR_TIMEOUT`），后端两处超时却是
`LLM_TIMEOUT_SECONDS or 130`（设置默认 120）。慢模型下两层各掐各的：
sidecar 先在 90 秒抛「对话超时」，用户以为模型死了，其实后端还愿意等。

## 改法

1. **单一口径**：后端把 `timeoutSeconds`（来自 `LLM_TIMEOUT_SECONDS`，默认 120）
   随请求下发；sidecar 的每轮计时器优先用它，环境变量默认只作直接调用时的兜底。
2. **兜底让位**：后端 HTTP 客户端超时 = 口径 + 10 秒 —— 真正的截止由 sidecar 计时，
   超时报文统一从那边出，不让 httpx 抢先掐出另一句文案。
3. **断流自动重试一次**：只在**还没转出任何一行**时重试；已吐出的内容不能撤，
   重试会让模型答两遍、工具跑两遍。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "terminator" / "api" / "app.py"
SIDECAR = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


# ------------------------------------------------------------ 单一口径


def test_timeout_fallback_is_120_everywhere():
    """`or 130` 这个游离兜底必须消失，两处都归 120（与设置默认一致）。"""
    src = _read(APP)
    assert "llm_timeout_seconds or 130" not in src
    assert src.count("llm_timeout_seconds or 120") >= 2


def test_backend_passes_timeout_to_sidecar():
    """后端随请求下发 `timeoutSeconds`，sidecar 才有统一口径可用。"""
    src = _read(APP)
    assert src.count('"timeoutSeconds": float(live.llm_timeout_seconds or 120)') == 2


def test_sidecar_prefers_request_timeout():
    """sidecar 每轮计时器优先用请求里的 `timeoutSeconds`。"""
    src = _read(SIDECAR)
    m = re.search(
        r"const runTimeoutMs = Number\(body\.timeoutSeconds\) > 0\s*\n\s*\? Number\(body\.timeoutSeconds\) \* 1000\s*\n\s*: RUN_TIMEOUT_MS;",
        src,
    )
    assert m, "没找到按 `body.timeoutSeconds` 计算 `runTimeoutMs` 的代码"
    assert "setTimeout(() => controller.abort(new Error(\"对话超时\")), runTimeoutMs)" in src


def test_sidecar_env_default_still_fallback():
    """直接调用 sidecar（不经后端）时，环境变量默认仍然有效。"""
    src = _read(SIDECAR)
    assert "PI_SIDECAR_TIMEOUT" in src
    assert "90 * 1000" in src


# ------------------------------------------------------- 兜底让位 + 重试


def test_http_timeout_leaves_grace_for_sidecar():
    """HTTP 层比口径多 10 秒：超时报文统一从 sidecar 出。"""
    src = _read(APP)
    assert "timeout=chat_timeout + 10" in src
    assert "timeout=chat_timeout," not in src, "还有不带兜底余量的 httpx 调用"


def test_stream_relay_retries_once_on_empty_break():
    """断流自动重试一次，且只在零字节时。"""
    src = _read(APP)
    assert "for attempt in (1, 2):" in src
    # 三个异常分支都要先问「第一轮且还没吐过」才重试
    assert src.count("if attempt == 1 and not got_any:") == 3
    assert "got_any = True" in src


def test_non_stream_error_texts_kept():
    """重试语义别把两条路径的用户文案改没了。

    其中「对话服务没启动」那句的措辞在 #7 改成面向界面用户的话
    （不再贴 `cd tools/pi-sidecar && node server.mjs`），守护点保留。
    """
    src = _read(APP)
    assert "_SIDECAR_DOWN_HINT" in src
    assert "AI 对话服务没有启动" in src
    assert "对话超时（模型超过 {int(chat_timeout)} 秒没回）" in src
