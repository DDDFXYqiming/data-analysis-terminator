from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STRUCT = ROOT / "web" / "src" / "useEditorStructure.tsx"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def test_confirm_destructive_gates_both_accepts():
    src = _read(STRUCT)
    assert "confirmDestructive" in src
    m = re.search(r"acceptChange: \(id: string\) =>\s*confirmDestructive", src)
    assert m, "acceptChange 必须经过删除确认闸"
    m = re.search(r"acceptTurn: \(turnNo: number\) =>\s*confirmDestructive", src)
    assert m, "acceptTurn 必须经过删除确认闸"


def test_confirm_destructive_covers_all_del_kinds():
    src = _read(STRUCT)
    assert 'it.kind === "deleteChapter"' in src
    assert 'it.kind === "deleteSection"' in src
    assert 'it.kind === "removeBlock"' in src


def test_confirm_destructive_lists_impact_and_has_danger_button():
    src = _read(STRUCT)
    assert "it.summary" in src, "确认框要列出每一项删除的摘要（影响面）"
    assert 'okButtonProps: { danger: true }' in src
    assert "撤销本轮" in src, "要告诉用户删除后还能整体退回"


def test_non_destructive_passes_through():
    src = _read(STRUCT)
    m = re.search(r"if \(!dels\.length\) \{\s*onOk\(\);\s*return;\s*\}", src)
    assert m
