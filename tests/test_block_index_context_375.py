from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
SERVER = ROOT / "tools" / "pi-sidecar" / "turn-context.mjs"
SELECTION = ROOT / "web" / "src" / "useEditorSelection.ts"


def _read(p: Path) -> str:
    if not p.exists():
        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def test_app_sends_block_index():
    src = _read(APP)
    assert "context.blockIndex" in src
    assert "context.blockIndexTotal" in src


def test_index_is_one_based():
    src = _read(APP)
    idx = src.index("context.blockIndex =")
    line = src[idx: idx + 80]
    assert "selected.idx + 1" in line, f"没有 +1：{line}"


def test_selection_idx_is_zero_based():
    src = _read(SELECTION)
    assert "idx" in src
    structure = _read(ROOT / "web" / "src" / "useEditorStructure.tsx")
    assert "list[selected.idx]" in structure


def test_index_only_when_block_selected():
    src = _read(APP)
    idx = src.index("if (currentBlock) {")
    chunk = src[idx: idx + 1200]
    assert "if (selected && activeSec)" in chunk


def test_prompt_includes_index():
    src = _read(SERVER)
    idx = src.index("context.blockType || context.blockMetric")
    chunk = src[idx: idx + 1400]
    assert "blockIndex" in chunk
    assert "第 " in chunk, "没有把序号写进 prompt"


def test_prompt_includes_total():
    src = _read(SERVER)
    idx = src.index("context.blockType || context.blockMetric")
    chunk = src[idx: idx + 1400]
    assert "blockIndexTotal" in chunk
    assert "本节共" in chunk


def test_prompt_tells_model_not_to_ask():
    src = _read(SERVER)
    idx = src.index("context.blockType || context.blockMetric")
    chunk = src[idx: idx + 1400]
    assert "不要再问" in chunk


def test_missing_index_falls_back_gracefully():
    src = _read(SERVER)
    idx = src.index("const idx = Number(context.blockIndex)")
    chunk = src[idx: idx + 500]
    assert "Number.isFinite" in chunk
    assert '"?:"' in chunk or '""' in chunk
