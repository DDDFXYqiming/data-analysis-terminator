"""Bounded, local validation of image attachments to a single DAT chat turn."""

from __future__ import annotations

import base64
import binascii
import io
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import ClientDisconnect

MAX_CHAT_REQUEST = 12 * 1024 * 1024
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 3 * 1024 * 1024
MAX_IMAGE_TOTAL = 6 * 1024 * 1024
MAX_PIXELS = 16_000_000
MAX_EDGE = 8192

ImageType = Literal["image/png", "image/jpeg", "image/webp"]
_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}


class ChatImage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mimeType: ImageType
    data: str = Field(min_length=1, max_length=4 * ((MAX_IMAGE_BYTES + 2) // 3))


def verified_images(images: list[ChatImage]) -> list[dict[str, str]]:
    total = 0
    for image in images:
        try:
            data = base64.b64decode(image.data, validate=True)
        except (binascii.Error, ValueError) as error:
            raise HTTPException(422, "图片数据无法读取，请重新选择原图") from error
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "每张图片不得超过 3 MiB")
        total += len(data)
        if total > MAX_IMAGE_TOTAL:
            raise HTTPException(413, "一轮图片总大小不得超过 6 MiB")
        try:
            with Image.open(io.BytesIO(data), formats=list(_FORMATS.values())) as decoded:
                width, height = decoded.size
                if decoded.format != _FORMATS[image.mimeType]:
                    raise ValueError("image format mismatch")
                if width > MAX_EDGE or height > MAX_EDGE or width * height > MAX_PIXELS:
                    raise HTTPException(413, "图片分辨率过大，最长边不超过 8192 像素，总像素不超过 1600 万")
                if getattr(decoded, "is_animated", False):
                    raise HTTPException(422, "只支持静态 PNG、JPEG、WebP 图片")
                decoded.verify()
            with Image.open(io.BytesIO(data), formats=[_FORMATS[image.mimeType]]) as decoded:
                decoded.load()
        except Image.DecompressionBombError as error:
            raise HTTPException(413, "图片分辨率过大，请缩小后再发送") from error
        except (OSError, ValueError, SyntaxError) as error:
            raise HTTPException(422, "只支持能正常打开的静态 PNG、JPEG、WebP 图片") from error
    return [{"type": "image", **image.model_dump()} for image in images]


class BoundedChatRoute(APIRoute):
    """Cap JSON before validation; do not echo image bytes in FastAPI input errors."""

    def get_route_handler(self):
        original = super().get_route_handler()
        if self.path not in {"/api/chat", "/api/chat/stream"}:
            return original

        async def bounded(request: Request):
            declared = request.headers.get("content-length")
            if declared and declared.isdecimal() and int(declared) > MAX_CHAT_REQUEST:
                raise HTTPException(413, "对话请求太大，请减少图片数量或缩小图片")
            data = bytearray()
            try:
                async for chunk in request.stream():
                    if len(data) + len(chunk) > MAX_CHAT_REQUEST:
                        raise HTTPException(413, "对话请求太大，请减少图片数量或缩小图片")
                    data.extend(chunk)
            except ClientDisconnect:
                raise HTTPException(400, "浏览器在发送对话时断开") from None
            emitted = False

            async def receive():
                nonlocal emitted
                if emitted:
                    return await request.receive()
                emitted = True
                return {"type": "http.request", "body": bytes(data), "more_body": False}

            try:
                return await original(Request(request.scope, receive=receive))
            except RequestValidationError as error:
                if any("images" in item["loc"] or "imageService" in item["loc"] or
                       item["type"] == "json_invalid" for item in error.errors()):
                    raise HTTPException(422, "对话图片参数无效，最多可附带 4 张、每张不超过 3 MiB") from None
                # Another invalid field must not reflect a surrounding JSON body with images.
                safe_errors = [{key: value for key, value in item.items() if key not in {"input", "ctx"}}
                               for item in error.errors()]
                raise RequestValidationError(safe_errors) from None

        return bounded
