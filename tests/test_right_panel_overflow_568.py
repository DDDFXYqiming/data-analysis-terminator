"""右栏标签栏溢出（issue #568）的合同。

关闭按钮是唯一关闭入口，物理上不许被挤出可视区：
- 标签区（.right-panel-tabs）可横向滚动、可压缩（flex: 0 1 auto, min-width: 0）；
- 操作区（.right-panel-actions，含 ×）固定不缩（flex: 0 0 auto）。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "web" / "src" / "index.css"


def _read() -> str:
    if not CSS.exists():
        import pytest

        pytest.skip("index.css 不在这个检出里")
    return CSS.read_text(encoding="utf-8")


def _block(src: str, selector: str) -> str:
    at = src.find(selector + " {")
    assert at >= 0, f"找不到 {selector}"
    end = src.find("}", at)
    return src[at:end]


def test_tabs_shrink_and_scroll():
    src = _read()
    tabs = _block(src, ".right-panel-tabs")
    assert "flex: 0 1 auto" in tabs, "标签区要可压缩"
    assert "min-width: 0" in tabs
    assert "overflow-x: auto" in tabs, "放不下时横向滚动而不是挤别人"


def test_actions_never_shrink():
    src = _read()
    actions = _block(src, ".right-panel-actions")
    assert "flex: 0 0 auto" in actions, "操作区（含关闭按钮）固定不缩"


def test_tabs_compacted():
    """间距收紧给关闭按钮让位。"""
    src = _read()
    tab = _block(src, ".right-panel-tab")
    assert "padding: 0 7px" in tab
