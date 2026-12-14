"""AI 草稿认知与加块落位（#530 / #533 / #531）的合同。

## #530

草稿上下文只带每节「块数量」，「把第 3 块换成折线」AI 只能靠猜。
改法：每块带 no/type/metric/title 摘要，侧车逐块渲染。

## #533

上下文只带选中那一块的 type/metric/config，config 还截断 800 字，
没选中块时 AI 几乎不知道画布上有什么。
改法：所有块的摘要随草稿结构下发（同 #530），选中块配置预算 800→4000
且截断必须显式标记，不许静默丢。

## #531

AI 加块只能追加到节末。改法：addBlock 提案带 position（1=最前，
省略或超出末尾=追加），按位置插入而不是 append。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
STRUCT = ROOT / "web" / "src" / "useEditorStructure.tsx"
API = ROOT / "web" / "src" / "api.ts"
SIDE = ROOT / "tools" / "pi-sidecar" / "server.mjs"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


# ------------------------------------------------------------ #530 逐块摘要


def test_draft_context_carries_per_block_summaries():
    src = _read(APP)
    assert "no: i + 1" in src, "每块要带序号（第 N 块）"
    assert "type: b.type" in src
    assert "metric: b.metric" in src
    assert "title: t" in src, "标题摘要来自 config.title"
    # 不再只发块数量
    assert "blocks: (blocksOf(s) ?? []).length" not in src


def test_sidecar_renders_each_block():
    src = _read(SIDE)
    assert "第${b.no ?? \"?\"}块" in src
    assert "块数的话 AI 只能靠猜" in src
    # 逐块渲染发生在草稿结构段里
    assert re.search(r"for \(const b of s\.blocks\)", src)


# ------------------------------------------------------ #533 全块可见+预算


def test_config_budget_raised_with_marker():
    src = _read(SIDE)
    assert "slice(0, 800)" not in src, "800 静默截断必须去掉"
    assert "cfgText.length > 4000" in src
    assert "已截断，全文" in src, "截断必须显式标记"


def test_all_blocks_visible_not_only_selected():
    """选中块之外的块也要能看见 —— 摘要在 draftChapters 里全量下发。"""
    src = _read(APP)
    assert "blocks: (blocksOf(s) ?? []).map" in src


# ------------------------------------------------------- #531 加块带位置


def test_addblock_position_end_to_end():
    app = _read(APP)
    api = _read(API)
    st = _read(STRUCT)
    side = _read(SIDE)
    assert "position?: number" in api, "DraftOp addBlock 要带 position"
    assert "position: op.position != null ? Number(op.position) : undefined" in app
    assert "opts?: { type?: string; title?: string; summary?: string; position?: number }" in st
    assert 'description: "插入位置' in side, "工具 schema 要声明 position"


def test_addblock_inserts_at_position_not_append():
    st = _read(STRUCT)
    assert "list.splice(place(list.length), 0, block)" in st
    assert "place = (len: number)" in st
    # 1=最前的换算：trunc(position) - 1
    assert "Math.trunc(opts.position) - 1" in st


def test_addblock_position_clamped():
    """越界位置要夹回 [1, len+1]，不能插入幽灵下标。"""
    st = _read(STRUCT)
    assert "Math.max(0, Math.min(len" in st
