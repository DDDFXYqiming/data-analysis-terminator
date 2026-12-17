from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
PANE = ROOT / "web" / "src" / "usePaneWidth.ts"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def test_collapsed_width_is_the_44px_constant():
    src = _read(PANE)
    assert "COLLAPSED_WIDTH = 44" in src
    assert "? Math.min(Math.max(live ?? capped" in src
    assert ": COLLAPSED_WIDTH" in src


def test_picker_renders_inside_inspector():
    src = _read(APP)
    assert "layout.right === \"picker\"" in src or 'rightPane === "picker"' in src
    idx = src.find("BlockPicker")
    assert idx > 0, "App.tsx 里没有 BlockPicker —— 面板可能被挪走了"


def test_width_comes_from_the_css_variable():
    css = ROOT / "web" / "src" / "index.css"
    if not css.exists():
        import pytest

        pytest.skip("index.css 不在这个检出里")
    text = css.read_text(encoding="utf-8")
    assert "width: var(--right-pane-w" in text


def test_percent_cap_allows_a_readable_panel():
    src = _read(PANE)
    m = re.search(r"const byPercent = viewportWidth \* ([\d.]+)", src)
    assert m, "`maxWidthFor` 的百分比写法变了，先确认"
    pct = float(m.group(1))
    assert 1536 * pct >= 300, f"1536 下百分比上限只有 {1536 * pct}，不够 MIN_WIDTH"
    reserve = 1536 - 248 - 8 - 598
    assert min(1536 * pct, reserve) >= 300
