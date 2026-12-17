from __future__ import annotations

from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "terminator" / "api" / "app.py"
STRUCT = ROOT / "web" / "src" / "useEditorStructure.tsx"
APP_TSX = ROOT / "web" / "src" / "App.tsx"
CSS = ROOT / "web" / "src" / "index.css"
LEDGERS = ROOT / "web" / "src" / "components" / "Ledgers.tsx"
LEDGER_FIELDS = ROOT / "web" / "src" / "components" / "LedgerFields.tsx"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("phase", ["health", "message"])
def test_sidecar_unavailable_gives_actionable_error(monkeypatch, tmp_path, stream, phase):
    from fastapi.testclient import TestClient
    from terminator import chat_history
    from terminator.api.app import app
    from terminator.config import settings

    live = settings.Settings(_env_file=None, LLM_BASE_URL="https://test.invalid/v1", LLM_MODEL="demo", LLM_API_KEY="stub")
    monkeypatch.setattr(settings, "get_settings", lambda: live)
    monkeypatch.setattr(chat_history, "CHAT_DIR", tmp_path)
    attempts = []

    def fail(*args, **kwargs):
        attempts.append("request")
        raise httpx.ConnectError("unavailable")

    async def fail_stream(*args, **kwargs):
        fail()

    def ready(*args, **kwargs):
        return httpx.Response(200, json={"strictModelSelection": True, "modelSelectionProtocol": 3})

    monkeypatch.setattr(httpx, "get", fail if phase == "health" else ready)
    monkeypatch.setattr(httpx, "post", fail)
    monkeypatch.setattr(httpx.AsyncClient, "send", fail_stream)
    with TestClient(app) as client:
        path = "/api/chat/stream" if stream else "/api/chat"
        response = client.post(path, json={"conversationId": "offline", "text": "hi"})
    streaming_error = stream and phase == "message"
    assert len(attempts) == (2 if streaming_error else 1)
    assert response.status_code == (200 if streaming_error else 503)
    message = response.json()["error" if streaming_error else "detail"]
    assert "AI 对话服务没有启动，暂时不能对话" in message
    assert "请确认" in message and "管理员" in message
    assert "node server.mjs" not in message


def test_locate_target_derives_from_pending_change() -> None:
    src = _read(STRUCT)
    assert "export function locateOf(" in src
    assert "updateBlock" in src and "moveBlock" in src and "duplicateBlock" in src
    assert "addBlock" in src
    assert 'lastIndexOf(":")' in src, "块类 targetId 是 sectionId:index，要从最后一个冒号切"


def test_accept_goes_through_locate_helper() -> None:
    src = _read(STRUCT)
    assert "acceptWithLocate" in src
    assert "setLocateSignal" in src
    assert "locateSignal" in src, "要作为返回值暴露给 App"
    assert "draftOps.getPending()" in src


def test_accept_still_passes_destructive_gate() -> None:
    import re

    src = _read(STRUCT)
    assert re.search(r"acceptChange: \(id: string\) =>\s*confirmDestructive", src)
    assert re.search(r"acceptTurn: \(turnNo: number\) =>\s*confirmDestructive", src)


def test_app_scrolls_to_and_flashes_the_landing_block() -> None:
    src = _read(APP_TSX)
    assert "locateSignal" in src
    assert "locateFlash" in src
    assert 'dispatch({ type: "section", id: sectionId })' in src
    assert "scrollIntoView" in src
    assert "requestAnimationFrame" in src, "要等新小节画出来再滚"
    assert "locate-flash" in src, "块卡片要带上高亮 class"
    assert "window.setTimeout" in src, "高亮要自己淡掉，不能一直挂着"


def test_locate_flash_css_auto_fades() -> None:
    css = _read(CSS)
    assert ".block-card.locate-flash" in css
    assert "block-locate-flash" in css
    assert "prefers-reduced-motion" in css, "减少动效的用户不能被动画晃到"
    assert "1.6s" in css


def test_ledger_mock_tag_says_sample_data() -> None:
    assert "mock 数据" not in _read(LEDGERS)
    assert "示例数据" in _read(LEDGERS)


def test_ledger_field_mock_tag_says_sample_fields() -> None:
    assert "样例字段" not in _read(LEDGER_FIELDS)
    assert "示例字段" in _read(LEDGER_FIELDS)


def test_fallback_note_says_sample_data() -> None:
    src = _read(APP)
    assert "以下为 mock 数据" not in src
    assert "以下为示例数据" in src
