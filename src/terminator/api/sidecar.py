from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import HTTPException


def url() -> str:
    return os.environ.get("PI_SIDECAR_URL", "http://127.0.0.1:8791").rstrip("/")


UNAVAILABLE = "AI 对话服务没有启动，暂时不能对话。请确认 AI 对话服务已经启动（见部署说明），或者先联系管理员。"


def error_message(resp: httpx.Response) -> str:
    try:
        payload = resp.json()
    except ValueError:
        payload = None
    detail = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(detail, str) and detail.strip():
        return detail.strip()[:400]
    return f"对话服务返回 {resp.status_code}，请检查系统配置中的模型服务"


def require_strict_model_selection(*, images: bool = False) -> None:
    try:
        resp = httpx.get(f"{url()}/health", timeout=3.0)
    except httpx.ConnectError as exc:
        raise HTTPException(
            503, UNAVAILABLE
        ) from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(
            503, "AI 对话服务响应超时，无法确认能否严格使用所选模型。消息未发送，请检查服务状态后重试。"
        ) from exc
    data: Any = None
    try:
        data = resp.json()
    except ValueError:
        pass
    if (
        resp.status_code != 200
        or not isinstance(data, dict)
        or data.get("strictModelSelection") is not True
        or data.get("modelSelectionProtocol") != 3
    ):
        raise HTTPException(
            503,
            "AI 对话服务版本过旧或选模协议不兼容，无法保证按指定模型回答。消息未发送，请更新并重启对话服务后重试。",
        )
    if images and data.get("chatImageProtocol") != 1:
        raise HTTPException(503, "对话服务暂不支持收图，请更新并重启对话服务。图片没有发送。")
