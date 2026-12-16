from __future__ import annotations

import pytest


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    # 注意：包 `terminator.api` 的 __init__ 把 `app` 这个名字指向了 FastAPI **实例**，
    # 所以要按完整模块路径导入模块本身。
    import importlib

    app_module = importlib.import_module("terminator.api.app")
    return TestClient(app_module.app)


def test_chat_forwards_current_model_and_timeout(client, monkeypatch):
    """后端转发 /chat 时必须带上设置里的模型与超时。"""
    from terminator.config import settings as settings_module
    import httpx

    captured: dict[str, object] = {}

    class _FakeResp:
        status_code = 200

        @staticmethod
        def json():
            return {"content": "ok", "model": "magpie/test-model", "toolsUsed": []}

    def fake_post(url, json=None, timeout=None, **kw):
        captured["payload"] = json
        captured["timeout"] = timeout
        return _FakeResp()

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, timeout=None: type(
            "Health", (), {
                "status_code": 200,
                "json": staticmethod(lambda: {
                    "strictModelSelection": True,
                    "modelSelectionProtocol": 3,
                }),
            }
        )(),
    )

    real = settings_module.Settings(_env_file=None, LLM_BASE_URL="https://fake.invalid/v1",
                                    LLM_MODEL="chat", LLM_API_KEY="stub")
    monkeypatch.setattr(
        settings_module,
        "get_settings",
        lambda: real.model_copy(
            update={"llm_model": "xiaomi-token-plan-cn/mimo-v2.6-pro", "llm_timeout_seconds": 240}
        ),
    )

    r = client.post("/api/chat", json={"conversationId": "t1", "text": "hi"})
    assert r.status_code == 200, r.text

    payload = captured["payload"]
    assert payload["model"] == "xiaomi-token-plan-cn/mimo-v2.6-pro", (
        "设置里的模型必须随请求带过去 —— 不带就是旧行为（对话另走一套常量）"
    )
    assert "provider" not in payload
    # 超时来自配置 + 10 秒兜底（issue #540）：真正的截止由 sidecar 计时，
    # HTTP 层多留 10 秒，超时报文统一从 sidecar 出
    assert captured["timeout"] == 240.0 + 10, "超时要来自配置（+10 秒兜底），不能写死"


def test_chat_timeout_follows_settings(client, monkeypatch):
    """改超时，转发时的 timeout 跟着变 —— 证明它不是常量。"""
    from terminator.config import settings as settings_module
    import httpx

    captured: dict[str, object] = {}

    class _FakeResp:
        status_code = 200

        @staticmethod
        def json():
            return {"content": "ok", "model": "m", "toolsUsed": []}

    monkeypatch.setattr(
        httpx, "post", lambda url, json=None, timeout=None, **kw: (captured.update(timeout=timeout), _FakeResp())[1]
    )
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, timeout=None: type(
            "Health", (), {
                "status_code": 200,
                "json": staticmethod(lambda: {
                    "strictModelSelection": True,
                    "modelSelectionProtocol": 3,
                }),
            }
        )(),
    )

    real = settings_module.Settings(_env_file=None, LLM_BASE_URL="https://fake.invalid/v1",
                                    LLM_MODEL="chat", LLM_API_KEY="stub")
    monkeypatch.setattr(
        settings_module, "get_settings", lambda: real.model_copy(update={"llm_timeout_seconds": 45})
    )

    client.post("/api/chat", json={"conversationId": "t2", "text": "hi"})
    assert captured["timeout"] == 45.0 + 10, "跟着设置变（外加 10 秒兜底）就不是常量"


def test_chat_forwards_model_fallback_fields():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "src" / "terminator" / "api" / "app.py").read_text(
        encoding="utf-8"
    )
    assert "model_fallback" in src, "转发层必须把 model_fallback 带出去"
    assert "requested_model" in src, "转发层必须把 requested_model 也带出去"
    # 必须是在 /chat 的返回里，不是只出现在别处
    chat_seg = src[src.index("def chat_completion"):src.index("def chat_stream")]
    assert "model_fallback" in chat_seg, "要落在 /chat 的返回构造里"


def test_chat_forwards_thinking_level(client, monkeypatch):
    from terminator.config import settings as settings_module
    import httpx

    captured: dict[str, object] = {}

    class _FakeResp:
        status_code = 200

        @staticmethod
        def json():
            return {"content": "ok", "model": "m", "toolsUsed": []}

    def fake_post(url, json=None, timeout=None, **kw):
        captured["payload"] = json
        return _FakeResp()

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, timeout=None: type(
            "Health", (), {
                "status_code": 200,
                "json": staticmethod(lambda: {
                    "strictModelSelection": True,
                    "modelSelectionProtocol": 3,
                }),
            }
        )(),
    )

    real = settings_module.Settings(_env_file=None, LLM_BASE_URL="https://fake.invalid/v1",
                                    LLM_MODEL="chat", LLM_API_KEY="stub")
    monkeypatch.setattr(
        settings_module,
        "get_settings",
        lambda: real.model_copy(update={"llm_reasoning_effort": "low"}),
    )

    r = client.post("/api/chat", json={"conversationId": "t3", "text": "hi"})
    assert r.status_code == 200, r.text
    assert captured["payload"]["thinkingLevel"] == "low", (
        "设置里的思考等级必须随请求带过去，否则 Pi 用它自己的全局默认（high）"
    )


def test_chat_forwards_thinking_level_to_response():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "src" / "terminator" / "api" / "app.py").read_text(
        encoding="utf-8"
    )
    chat_seg = src[src.index("def chat_completion"):src.index("def chat_stream")]
    assert "thinking_level" in chat_seg, (
        "转发层必须把 thinking_level 带出去，否则前端看不到实际跑的档位"
    )
