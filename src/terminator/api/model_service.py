from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from contextlib import contextmanager
from threading import Lock
from typing import Any, Iterator

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from terminator.config.settings import Settings, validate_model_connection
from terminator.llm_client import OpenAICompatibleClient

router = APIRouter()
_ROUTES = {"openai-chat": "chat/completions", "openai-responses": "responses", "anthropic-messages": "messages"}
_lock = Lock()
_turns: dict[str, ModelTurn] = {}
_image_service_key = secrets.token_bytes(32)


def image_service(settings: Settings) -> str | None:
    if not settings.llm_chat_images:
        return None
    try:
        client = configured(settings)
    except HTTPException:
        return None
    identity = json.dumps(
        [client.endpoint(), client.protocol, client.model, settings.llm_auth_type, settings.llm_api_key],
        separators=(",", ":"),
    ).encode()
    return hmac.new(_image_service_key, identity, hashlib.sha256).hexdigest()


def configured(settings: Settings, *, require_name: bool = True) -> OpenAICompatibleClient:
    try:
        validate_model_connection(settings)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    required = [("模型地址", settings.llm_base_url), ("API 密钥", settings.llm_api_key)]
    if require_name:
        required.append(("模型名", settings.llm_model))
    missing = [label for label, value in required if not (value or "").strip()]
    if missing:
        raise HTTPException(400, "请到「系统配置 → 模型服务」填写" + "、".join(missing) + "。报告和 AI 对话共用这组设置。")
    return OpenAICompatibleClient(settings)


def candidate(live: Settings, changes: dict[str, str]) -> Settings:
    url = changes.get("LLM_BASE_URL", live.llm_base_url or "").strip().rstrip("/")
    if url != (live.llm_base_url or "").strip().rstrip("/") and live.llm_api_key:
        if not changes.get("LLM_API_KEY", "").strip():
            raise HTTPException(400, "测试其他模型地址时请填写该地址的密钥")
    try:
        context_window = int(changes.get("LLM_CONTEXT_WINDOW", live.llm_context_window))
        if not 8192 <= context_window <= 2_000_000:
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "对话上下文上限须为 8192–2000000 的整数") from exc
    return live.model_copy(update={
        "llm_base_url": url,
        "llm_model": changes.get("LLM_MODEL", live.llm_model).strip(),
        "llm_api_key": changes.get("LLM_API_KEY") or live.llm_api_key,
        "llm_protocol": changes.get("LLM_PROTOCOL", live.llm_protocol),
        "llm_auth_type": changes.get("LLM_AUTH_TYPE", live.llm_auth_type),
        "llm_reasoning_effort": changes.get("LLM_REASONING_EFFORT", live.llm_reasoning_effort),
        "llm_timeout_seconds": min(live.llm_timeout_seconds or 15, 15),
        "llm_context_window": context_window,
    })


def connection_problem(status: int) -> str:
    if status in (401, 403):
        return "模型服务拒绝访问，请核对 API 密钥、鉴权方式和模型权限。"
    if status == 429:
        return "模型服务已限流或额度不足，请稍后重试或检查额度。"
    if status in (400, 404, 422):
        return "模型服务未接受请求。请到「系统配置 → 模型服务」查看可用模型，核对模型名、接口协议和工具调用支持。"
    return "模型服务暂时不可用，请核对系统配置中的模型地址和服务状态。"


def available(client: OpenAICompatibleClient) -> tuple[list[str], str]:
    try:
        models = client.list_models()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403, 429):
            return [], connection_problem(exc.response.status_code)
        models = []
    except (httpx.HTTPError, ValueError):
        models = []
    if not models:
        return [], "未能读取模型列表。请核对服务地址，或手动输入服务商提供的模型名。"
    return models, "模型列表来自当前地址和密钥。请选择支持工具调用的模型用于 AI 对话。"


class ModelTurn:
    def __init__(self, settings: Settings):
        self.client = configured(settings)
        self.effort = (settings.llm_reasoning_effort or "").strip().lower()
        self.timeout = settings.llm_timeout_seconds or 120
        self.context_window = settings.llm_context_window
        self.image_service = image_service(settings)
        self.expires = 0.0
        self.error = ""

    def selection(self) -> dict[str, Any]:
        return {
            "model": self.client.model,
            "protocol": self.client.protocol,
            "thinkingLevel": self.effort or None,
            "timeoutSeconds": float(self.timeout),
            "contextWindow": self.context_window,
            "imageInput": self.image_service is not None,
        }

    @contextmanager
    def authorize(self, payload: dict[str, Any]) -> Iterator[None]:
        token = secrets.token_urlsafe(32)
        self.expires = time.monotonic() + self.timeout
        with _lock:
            _turns[token] = self
        payload["modelToken"] = token
        try:
            yield
        finally:
            with _lock:
                _turns.pop(token, None)
            payload.pop("modelToken", None)

    def request_body(self, body: dict[str, Any]) -> dict[str, Any]:
        if body.get("model") != self.client.model or body.get("stream") is not True:
            raise HTTPException(400, "模型请求与本轮设置不一致，已停止请求")
        self.client.apply_thinking(body)
        return body

    def failure(self, status: int) -> JSONResponse:
        self.error = connection_problem(status)
        return JSONResponse({"error": {"message": self.error}}, status_code=status)


@router.post("/internal/model/v1/{operation:path}", include_in_schema=False)
async def model_stream(operation: str, request: Request):
    auth = request.headers.get("authorization", "")
    token = auth.removeprefix("Bearer ") if auth.startswith("Bearer ") else request.headers.get("x-api-key", "")
    with _lock:
        turn = _turns.get(token)
    if not turn or time.monotonic() >= turn.expires or operation != _ROUTES[turn.client.protocol]:
        raise HTTPException(403, "无有效的本轮授权")
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "需要模型请求对象")
    body = turn.request_body(body)
    client = httpx.AsyncClient(timeout=turn.timeout)
    try:
        upstream = await client.send(
            client.build_request("POST", turn.client.endpoint(), json=body, headers=turn.client.headers()),
            stream=True,
        )
    except (httpx.HTTPError, ValueError):
        await client.aclose()
        return turn.failure(502)
    if not upstream.is_success or "text/event-stream" not in upstream.headers.get("content-type", "").lower():
        await upstream.aclose()
        await client.aclose()
        if upstream.is_success:
            turn.error = "该模型没有返回对话流。请检查模型是否支持流式输出和工具调用。"
            return JSONResponse({"error": {"message": turn.error}}, status_code=400)
        return turn.failure(upstream.status_code if upstream.status_code >= 400 else 502)

    async def events():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    turn.error = ""
    return StreamingResponse(events(), media_type="text/event-stream")
