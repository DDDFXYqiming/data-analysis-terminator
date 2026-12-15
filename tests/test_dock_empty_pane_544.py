from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
PANE = ROOT / "web" / "src" / "usePaneWidth.ts"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def test_collapsed_width_is_44():
    src = _read(PANE)
    assert "COLLAPSED_WIDTH = 44" in src


def test_dock_offset_follows_the_css_variable():
    """坞的 `right` = `--right-pane-w` + 20。变量对了，坞就对了。"""
    text = _read(CSS)
    m = re.search(r"\.zoom-dock\s*\{[^}]*?right:\s*calc\(var\(--right-pane-w[^)]*\)\s*\+\s*(\d+)px\)", text, re.S)
    assert m, "没找到 `.zoom-dock` 的 `right: calc(var(--right-pane-w...))`"
    assert int(m.group(1)) == 20, f"坞的右侧偏移是 {m.group(1)}px，实测基线是 20px"


def test_variable_is_written_by_app():
    """变量由 App 下发到 `.app-body`，坞和右栏都从那里读。"""
    src = _read(APP)
    assert '"--right-pane-w"' in src
