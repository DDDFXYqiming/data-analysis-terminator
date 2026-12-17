from __future__ import annotations

import time
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from terminator.api import model_service, sidecar, yaml_io
from terminator.api import response_types as responses
from terminator.config import settings as runtime_settings

router = APIRouter()


class SettingItemModel(BaseModel):
    """配置项及其脱敏状态。敏感项仅提供设置状态和脱敏提示。"""

    masked: bool
    value: str | None = None
    preview: str | None = None
    filled: bool


class SettingsGroupModel(BaseModel):
    """设置页的分组（Elasticsearch / 问答模型 / 报告模型 …）。"""

    key: str
    label: str
    fields: list[str]


class SettingsEffectiveModel(BaseModel):
    """**进程内实际生效**的模型配置。

    与磁盘上的 `.env` 对照着看：设置页显示新值、而这里是旧值时，
    就说明保存了但还没生效。`LLM_API_KEY` 只回长度，不回原值。
    """

    model_config = {"extra": "allow"}

    LLM_BASE_URL: str | None = None
    LLM_MODEL: str | None = None
    LLM_CHAT_IMAGES: bool | None = None
    CHAT_IMAGE_SERVICE: str | None = None
    LLM_PROTOCOL: str | None = None
    LLM_AUTH_TYPE: str | None = None
    LLM_REASONING_EFFORT: str | None = None
    LLM_TIMEOUT_SECONDS: float | None = None
    LLM_CONTEXT_WINDOW: int | None = None
    LLM_API_KEY: str | None = None
    ES_URL: str | None = None
    ES_INDEX: str | None = None
    ES_VERIFY_CERTS: bool | None = None


class SettingsResponse(BaseModel):
    """/api/settings 的响应。"""

    settings: dict[str, SettingItemModel]
    groups: list[SettingsGroupModel]
    effective: SettingsEffectiveModel | None = None


@router.get("/api/settings", response_model=SettingsResponse, response_model_exclude_none=True)
def get_settings() -> dict[str, Any]:
    """读取配置项、分组及当前进程的生效值。敏感项仅返回脱敏提示。"""
    live = runtime_settings.get_settings()
    image_service = model_service.image_service(live)
    return {
        "settings": yaml_io.read_env_masked(),
        "groups": yaml_io.ENV_GROUPS,
        "effective": {
            "LLM_BASE_URL": yaml_io.safe_endpoint(live.llm_base_url),
            "LLM_MODEL": live.llm_model,
            "LLM_CHAT_IMAGES": live.llm_chat_images,
            "CHAT_IMAGE_SERVICE": image_service,
            "LLM_PROTOCOL": live.llm_protocol,
            "LLM_AUTH_TYPE": live.llm_auth_type,
            "LLM_REASONING_EFFORT": live.llm_reasoning_effort or "",
            "LLM_TIMEOUT_SECONDS": live.llm_timeout_seconds,
            "LLM_CONTEXT_WINDOW": live.llm_context_window,
            "LLM_API_KEY": (
                f"***（{len(live.llm_api_key)} 字符）" if live.llm_api_key else None
            ),
            "ES_URL": yaml_io.safe_endpoint(live.es_url),
            "ES_INDEX": live.es_index,
            "ES_VERIFY_CERTS": live.es_verify_certs,
        },
    }


@router.put("/api/settings", response_model=responses.SettingsSaved)
def put_settings(body: dict[str, Any]) -> dict[str, Any]:
    """校验 settings 后更新 .env 并重载当前 API 进程的配置及模型客户端。其他进程需单独重载。"""
    values = body.get("settings") or {}
    if not isinstance(values, dict):
        raise HTTPException(400, "settings 必须是对象")

    from terminator.llm_client import reset_llm_client

    try:
        written = yaml_io.write_env(values)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(400, "配置文件写入失败，请检查目录权限和占用情况") from exc

    runtime_settings.reload_settings()
    reset_llm_client()

    return {
        "ok": True,
        "written": written,
        "applied": sorted(values.keys()),
    }


@router.post("/api/settings/test-connection", response_model=responses.ConnectionTest)
def test_connection(body: dict[str, Any]) -> dict[str, Any]:
    """分别测试 Elasticsearch 和模型服务。可传入未保存的 settings 覆盖当前配置，测试不写盘或回显密钥。"""
    kind = str(body.get("kind") or "")
    overrides = body.get("settings") or {}
    if kind not in ("es", "model", "models"):
        raise HTTPException(400, "kind 只能是 es、model 或 models")
    if not isinstance(overrides, dict):
        raise HTTPException(400, "settings 必须是对象")

    live = runtime_settings.get_settings()

    submitted = runtime_settings.env_changes(overrides)

    def pick(env_name: str, current: str | None) -> str | None:
        value = submitted.get(env_name, "").strip()
        return value or current

    started = time.perf_counter()

    if kind == "es":
        url = pick("ES_URL", live.es_url) or ""
        host, port = "", 0
        try:
            import socket
            from urllib.parse import urlparse

            parsed = urlparse(url)
            host = parsed.hostname or ""
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            with socket.create_connection((host, port), timeout=0.6):
                pass
        except Exception as exc:
            return {
                "ok": False,
                "kind": "es",
                "message": f"连不上 Elasticsearch（{host}:{port}）：{type(exc).__name__}。确认服务已启动、地址和端口正确。",
            }
        return {
            "ok": True,
            "kind": "es",
            "message": f"Elasticsearch 可达（{host}:{port}）",
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }

    candidate = model_service.candidate(live, submitted)
    client = model_service.configured(candidate, require_name=kind != "models")
    if kind == "models":
        models, message = model_service.available(client)
        return {"ok": bool(models), "kind": kind, "models": models, "message": message}
    try:
        answer = client.chat("ping", system_message="连通性测试，只回复两个字：正常")
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        models = model_service.available(client)[0] if status in (400, 404, 422) else []
        problem = model_service.connection_problem(status)
        if models and client.model not in models:
            problem = "当前列表中没有这个模型。请从下方选择，或向服务商核对模型名。"
        return {"ok": False, "kind": kind, "models": models, "message": problem}
    except Exception:
        return {"ok": False, "kind": kind, "message": model_service.connection_problem(502)}
    if not answer or not answer.strip():
        return {"ok": False, "kind": kind, "message": "模型未返回有效文字，请检查模型名和接口协议。"}
    message = f"模型可用（{client.model}）"
    if body.get("checkChat") is True:
        try:
            sidecar.require_strict_model_selection()
            model_turn = model_service.ModelTurn(candidate)
            probe = model_turn.selection()
            with model_turn.authorize(probe):
                response = httpx.post(f"{sidecar.url()}/check-model", json=probe, timeout=model_turn.timeout + 2)
            if response.status_code != 200 or response.json().get("model") != client.model:
                raise HTTPException(502, model_turn.error or sidecar.error_message(response))
        except HTTPException as exc:
            return {"ok": False, "kind": kind, "message": f"报告连接成功，AI 对话未通过。{exc.detail}"}
        except (httpx.HTTPError, ValueError):
            return {"ok": False, "kind": kind, "message": "报告连接成功，AI 对话服务未响应，请检查服务状态。"}
        message = f"报告和 AI 对话均已连通（{client.model}）"
    return {
        "ok": True, "kind": kind, "message": message,
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }
