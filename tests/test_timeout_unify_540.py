from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from terminator import chat_history
from terminator.api.app import app
from terminator.config import settings

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "terminator" / "api" / "app.py"
SIDECAR = ROOT / "tools" / "pi-sidecar" / "server.mjs"


@pytest.mark.parametrize("configured, expected", [(0, 120), (275, 275)])
@pytest.mark.parametrize("route", ["chat", "chat/stream"])
def test_timeout_is_shared_by_both_transports(monkeypatch, tmp_path, route, configured, expected):
    live = settings.Settings(_env_file=None, LLM_TIMEOUT_SECONDS=configured,
                             LLM_BASE_URL="https://test.invalid/v1", LLM_MODEL="name", LLM_API_KEY="stub")
    monkeypatch.setattr(settings, "get_settings", lambda: live)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, json={
        "strictModelSelection": True, "modelSelectionProtocol": 3,
    }))
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    captured = []

    def post(url, *, json, headers, timeout):
        captured.append((json["timeoutSeconds"], timeout, headers["X-Request-ID"], headers["X-DAT-Turn-ID"]))
        return httpx.Response(200, json={"content": "ok"})

    async def send(self, request, **kwargs):
        payload = json.loads(request.content)
        captured.append((
            payload["timeoutSeconds"], self.timeout.read, request.headers["X-Request-ID"], request.headers["X-DAT-Turn-ID"],
        ))
        return httpx.Response(200, json={"content": "ok", "done": True})

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(app) as client:
        response = client.post(f"/api/{route}", json={"conversationId": "clock", "text": "hi"})
    assert response.status_code == 200 and response.json()["content"] == "ok"
    request_id = response.headers["X-Request-ID"]
    turn_id = response.headers["X-DAT-Turn-ID"]
    assert re.fullmatch(r"[a-f0-9]{32}", request_id) and re.fullmatch(r"[a-f0-9]{32}", turn_id)
    assert captured == [(expected, expected + 10, request_id, turn_id)]


def test_sidecar_prefers_request_timeout():
    """sidecar 每轮计时器优先用请求里的 `timeoutSeconds`。"""
    src = SIDECAR.read_text(encoding="utf-8")
    m = re.search(
        r"const runTimeoutMs = Number\(body\.timeoutSeconds\) > 0\s*\n\s*\? Number\(body\.timeoutSeconds\) \* 1000\s*\n\s*: RUN_TIMEOUT_MS;",
        src,
    )
    assert m, "没找到按 `body.timeoutSeconds` 计算 `runTimeoutMs` 的代码"
    assert "setTimeout(() => controller.abort(new Error(\"对话超时\")), runTimeoutMs)" in src


def test_sidecar_env_default_still_fallback():
    """直接调用 sidecar（不经后端）时，环境变量默认仍然有效。"""
    src = SIDECAR.read_text(encoding="utf-8")
    assert "PI_SIDECAR_TIMEOUT" in src
    assert "90 * 1000" in src


# ------------------------------------------------------- 兜底让位 + 重试


def test_stream_relay_retries_once_on_empty_break():
    """断流自动重试一次，且只在零字节时。"""
    src = APP.read_text(encoding="utf-8")
    assert "for attempt in (1, 2):" in src
    # 三个异常分支都要先问「第一轮且还没吐过」才重试
    assert src.count("if attempt == 1 and not got_any:") == 3
    assert "got_any = True" in src


def test_non_stream_error_texts_kept():
    """重试语义别把两条路径的用户文案改没了。

    其中「对话服务没启动」那句的措辞在 #7 改成面向界面用户的话
    （不再贴 `cd tools/pi-sidecar && node server.mjs`），守护点保留。
    """
    src = APP.read_text(encoding="utf-8")
    assert "_SIDECAR_DOWN_HINT" in src
    assert "AI 对话服务没有启动" in src
    assert "对话超时（模型超过 {int(chat_timeout)} 秒没回）" in src
