from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
STRUCT = ROOT / "web" / "src" / "useEditorStructure.tsx"
API = ROOT / "web" / "src" / "api.ts"
SIDE = ROOT / "tools" / "pi-sidecar" / "turn-context.mjs"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def test_draft_context_carries_per_block_summaries():
    src = _read(APP)
    assert "no: i + 1" in src, "每块要带序号（第 N 块）"
    assert "type: b.type" in src
    assert "metric: b.metric" in src
    assert "title: t" in src, "标题摘要来自 config.title"
    assert "blocks: (blocksOf(s) ?? []).length" not in src


def test_sidecar_renders_each_block():
    src = _read(SIDE.with_name("query-tools.mjs"))
    assert "第${b.no ?? \"?\"}块" in src
    assert '共 ${section.blockCount} 块' in src
    assert 'b.type, b.metric, title' in src
    assert 'lines.push(`    · ${bits}`)' in src
    assert re.search(r"for \(const b of s\.blocks\)", src)


def test_config_budget_raised_with_marker():
    src = _read(SIDE)
    assert "slice(0, 800)" not in src, "800 静默截断必须去掉"
    assert "cfgText.length > 4000" in src
    assert "已截断，全文" in src, "截断必须显式标记"


def test_all_blocks_visible_not_only_selected():
    src = _read(APP)
    assert "blocks: (blocksOf(s) ?? []).map" in src


def test_addblock_position_end_to_end():
    app = _read(APP)
    api = _read(API)
    st = _read(STRUCT)
    side = _read(SIDE.with_name("block-tools.mjs"))
    assert "position?: number" in api, "DraftOp addBlock 要带 position"
    assert "position: op.position != null ? Number(op.position) : undefined" in app
    assert "opts?: { type?: string; title?: string; summary?: string; position?: number }" in st
    assert 'description: "插入位置' in side, "工具 schema 要声明 position"


def test_addblock_inserts_at_position_not_append():
    st = _read(STRUCT)
    assert "list.splice(place(list.length), 0, block)" in st
    assert "place = (len: number)" in st
    assert "Math.trunc(opts.position) - 1" in st


def test_addblock_position_clamped():
    st = _read(STRUCT)
    assert "Math.max(0, Math.min(len" in st
