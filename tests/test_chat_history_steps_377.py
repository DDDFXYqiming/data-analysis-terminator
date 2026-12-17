from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TYPES = ROOT / "web" / "src" / "chat" / "types.ts"
PANEL = ROOT / "web" / "src" / "chat" / "ChatPanel.tsx"


def _read(p: Path) -> str:
    if not p.exists():
        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def test_message_type_has_steps():
    src = _read(TYPES)
    assert "steps?: {" in src
    assert "stepId" in src and "tool" in src and "state" in src


def test_types_does_not_import_use_chat():
    src = _read(TYPES)
    assert "from \"./useChat\"" not in src


def test_panel_renders_history_steps():
    src = _read(PANEL)
    assert "m.steps?.length" in src
    assert "chat-msg-steps" in src


def test_history_is_collapsed_by_default():
    src = _read(PANEL)
    idx = src.index('className="chat-msg-steps"')
    chunk = src[max(0, idx - 200): idx + 60]
    assert "<details" in chunk
    assert " open=" not in chunk and "open={" not in chunk


def test_history_shows_failure_reason():
    src = _read(PANEL)
    idx = src.index("m.steps?.length")
    chunk = src[idx: idx + 1800]
    assert "m.steps.map(renderStep)" in chunk
    assert "step.error" in src.split("const renderStep =")[1].split("</li>")[0]
    assert "含失败" in chunk


def test_history_shows_duration():
    src = _read(PANEL)
    idx = src.index("m.steps?.length")
    chunk = src[idx: idx + 1800]
    assert "m.steps.map(renderStep)" in chunk
    assert "step.ms" in src.split("const renderStep =")[1].split("</li>")[0]
