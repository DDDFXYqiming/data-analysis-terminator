import base64
import io
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from terminator import chat_history
from terminator.api import chat_routes, model_service, sidecar
from terminator.api.chat_images import ChatImage, MAX_IMAGE_BYTES, verified_images
from terminator.config.settings import Settings


def attachment(fmt="PNG", mime="image/png", size=(32, 24), frames=False):
    image = Image.new("RGB", size, (19, 84, 156))
    stream = io.BytesIO()
    if frames:
        image.save(stream, fmt, save_all=True, append_images=[Image.new("RGB", size, (1, 2, 3))])
    else:
        image.save(stream, fmt)
    return {"mimeType": mime, "data": base64.b64encode(stream.getvalue()).decode()}


def settings(model="test-vision", enabled=True, endpoint="http://127.0.0.1:6410/v1"):
    return Settings(LLM_MODEL=model, LLM_CHAT_IMAGES=enabled, LLM_BASE_URL=endpoint, LLM_API_KEY="fiction-only")


@pytest.mark.parametrize("fmt,mime", [("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")])
def test_supported_images_pass_as_native_pi_image_parts(fmt, mime):
    raw = attachment(fmt, mime)
    assert verified_images([ChatImage(**raw)]) == [{"type": "image", **raw}]


@pytest.mark.parametrize("raw,code", [
    ({"mimeType": "image/png", "data": "invalid"}, 422),
    (attachment("JPEG", "image/png"), 422),
    (attachment("PNG", "image/png", frames=True), 422),
    (attachment(size=(8200, 1)), 413),
    (attachment(size=(4100, 4100)), 413),
])
def test_invalid_or_large_images_are_not_accepted(raw, code):
    with pytest.raises(HTTPException) as error:
        verified_images([ChatImage(**raw)])
    assert error.value.status_code == code


def test_decoded_total_limit(monkeypatch):
    import terminator.api.chat_images as images

    good = ChatImage(**attachment())
    bytes_in_picture = len(base64.b64decode(good.data))
    monkeypatch.setattr(images, "MAX_IMAGE_TOTAL", 2 * bytes_in_picture - 1)
    with pytest.raises(HTTPException) as error:
        verified_images([good, good])
    assert error.value.status_code == 413


def test_image_service_is_bound_to_effective_model_destination_and_credential():
    key = model_service.image_service(settings())
    assert isinstance(key, str) and len(key) == 64
    assert key == model_service.image_service(settings())
    assert model_service.image_service(settings(model="text-model")) != key
    assert model_service.image_service(settings(endpoint="http://127.0.0.1:6411/v1")) != key
    assert model_service.image_service(settings().model_copy(update={"llm_api_key": "fiction-2"})) != key
    assert model_service.image_service(settings(enabled=False)) is None


def test_before_pi_never_downgrades_or_echoes_private_attachment(tmp_path, monkeypatch):
    current = settings()
    monkeypatch.setattr(chat_routes.runtime_settings, "get_settings", lambda: current)
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path / "history")
    app = FastAPI()
    app.include_router(chat_routes.chat_router(tmp_path))
    client = TestClient(app)
    body = {"text": "", "conversationId": "fiction", "images": [attachment()]}
    image = body["images"][0]["data"]
    correct = model_service.image_service(current)
    response = client.post("/api/chat/stream", json={**body, "imageService": "a" * 64})
    assert response.status_code == 409 and image not in response.text
    response = client.post("/api/chat/stream", json={**body, "imageService": correct, "context": {"orderEvidenceToken": "scope"}})
    assert response.status_code == 400 and image not in response.text
    response = client.post("/api/chat/stream", json={**body, "imageService": correct, "images": [attachment()] * 5})
    assert response.status_code == 422 and image not in response.text
    response = client.post("/api/chat/stream", json={**body, "imageService": correct, "text": [image]})
    assert response.status_code == 422 and image not in response.text
    encoded_oversize = "a" * (4 * (MAX_IMAGE_BYTES // 3) + 8)
    response = client.post("/api/chat/stream", json={**body, "imageService": correct, "images": [{"mimeType": "image/png", "data": encoded_oversize}]})
    assert response.status_code == 422 and "aaaaa" not in response.text
    response = client.post("/api/chat/stream", content=b"a" * (13 * 1024 * 1024))
    assert response.status_code == 413 and "aaaaa" not in response.text
    current = settings(enabled=False)
    response = client.post("/api/chat/stream", json={**body, "imageService": correct})
    assert response.status_code == 409
    assert "未开启图片输入" in response.json()["detail"]
    assert not (tmp_path / "history").exists()


def test_old_pi_health_still_supports_plain_text_but_not_image(monkeypatch):
    monkeypatch.setattr(sidecar.httpx, "get", lambda *a, **kw: SimpleNamespace(
        status_code=200, json=lambda: {"strictModelSelection": True, "modelSelectionProtocol": 3},
    ))
    sidecar.require_strict_model_selection()
    with pytest.raises(HTTPException) as error:
        sidecar.require_strict_model_selection(images=True)
    assert error.value.status_code == 503


def test_only_count_persists_and_image_only_turn_can_restore_text_history(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path / "history")
    chat_history.append_user("fiction", "", scope="sample", turn="a" * 32, imageCount=2, images=[attachment()])
    chat_history.record_reply("fiction", {"content": "虚构图像结果"}, scope="sample", turn="a" * 32, trial_receipt=None)
    history = chat_history.read_history("fiction")
    assert (history[0].get("imageCount"), "images" in history[0]) == (2, False)
    assert chat_history.completed_turns("fiction", "sample") == [
        {"user": "［历史轮附带图片，原图不会再次发送］", "assistant": "虚构图像结果"},
    ]
