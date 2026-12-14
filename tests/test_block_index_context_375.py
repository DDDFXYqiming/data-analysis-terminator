from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"
SELECTION = ROOT / "web" / "src" / "useEditorSelection.ts"


def _read(p: Path) -> str:
    if not p.exists():
        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


# ------------------------------------------------------------ 前端下发序号


def test_app_sends_block_index():
    src = _read(APP)
    assert "context.blockIndex" in src
    assert "context.blockIndexTotal" in src


def test_index_is_one_based():
    """`selected.idx` 是 0-based，工具认 1-based —— 必须 +1。

    差一错误最阴：同节常有多个同指标块，改错了一眼看不出来。
    """
    src = _read(APP)
    idx = src.index("context.blockIndex =")
    line = src[idx: idx + 80]
    assert "selected.idx + 1" in line, f"没有 +1：{line}"


def test_selection_idx_is_zero_based():
    """钉住上游事实：如果哪天 `selected.idx` 改成 1-based，这条会红。"""
    src = _read(SELECTION)
    assert "idx" in src
    # 画布那边是 list[selected.idx]，0-based
    structure = _read(ROOT / "web" / "src" / "useEditorStructure.tsx")
    assert "list[selected.idx]" in structure


def test_index_only_when_block_selected():
    """没选中块就不下发 —— 不能凭空猜一个序号。"""
    src = _read(APP)
    idx = src.index("if (currentBlock) {")
    chunk = src[idx: idx + 1200]
    assert "if (selected && activeSec)" in chunk


# ---------------------------------------------------------- sidecar 用起来


def test_prompt_includes_index():
    src = _read(SERVER)
    idx = src.index("context.blockType || context.blockMetric")
    chunk = src[idx: idx + 1400]
    assert "blockIndex" in chunk
    assert "第 " in chunk, "没有把序号写进 prompt"


def test_prompt_includes_total():
    """带上「本节共 N 块」—— 只说第几个，无法发现界面/模型对不上。"""
    src = _read(SERVER)
    idx = src.index("context.blockType || context.blockMetric")
    chunk = src[idx: idx + 1400]
    assert "blockIndexTotal" in chunk
    assert "本节共" in chunk


def test_prompt_tells_model_not_to_ask():
    """光给序号不够 —— 要明说「不要再问第几块」。

    模型很保守，没这句它会再确认一次，用户还是要重复回答。
    """
    src = _read(SERVER)
    idx = src.index("context.blockType || context.blockMetric")
    chunk = src[idx: idx + 1400]
    assert "不要再问" in chunk


def test_missing_index_falls_back_gracefully():
    """老前端不发 blockIndex 时不能让 prompt 出现「第 NaN 块」。"""
    src = _read(SERVER)
    idx = src.index("const idx = Number(context.blockIndex)")
    chunk = src[idx: idx + 500]
    assert "Number.isFinite" in chunk
    # 拿不到就退回不带序号的形式（空串）
    assert '"?:"' in chunk or '""' in chunk
