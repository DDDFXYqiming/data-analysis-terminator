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


def _pane_width_call(src: str) -> str:
    """取出 `usePaneWidth(...)` 的实参文本（含换行）。"""
    m = re.search(r"const paneWidth = usePaneWidth\((.*?)\);", src, re.S)
    assert m, "没找到 `const paneWidth = usePaneWidth(...)` —— 这段可能被重构了，先确认"
    return m.group(1)


# ------------------------------------------------------------------ 核心判据


def test_picker_is_not_treated_as_collapsed():
    call = _pane_width_call(_read(APP))
    assert "picker" not in call, (
        "`usePaneWidth` 的实参里不该再出现 picker —— 打开添加块面板恰恰说明"
        "用户要用右栏，把它判成收起会让面板塌成 44px（#399）"
    )


def test_not_gated_on_editor_body_tab():
    """issue #532：右栏在任何编辑视图都可用，不再被 body 页独占。

    `expanded` 跟随 `layout.right` 的实际可见性（hidden / 竖条不算展开）。
    """
    call = _pane_width_call(_read(APP))
    assert 'view === "editor"' in call
    assert 'layout.right !== "hidden"' in call
    assert 'layout.right !== "inspector-empty"' in call
    assert 'editorTab === "body"' not in call, (
        "右栏又绑回 body 页了 —— 台账/数据结构页的对话会再消失（#532）"
    )


def test_collapsed_width_is_the_44px_constant():
    """确认 44 这个数确实来自 `COLLAPSED_WIDTH`，不是别处算出来的。"""
    src = _read(PANE)
    assert "COLLAPSED_WIDTH = 44" in src
    # width 在不能并排时取 COLLAPSED_WIDTH
    assert "? Math.min(Math.max(live ?? capped" in src
    assert ": COLLAPSED_WIDTH" in src


def test_picker_renders_inside_inspector():
    src = _read(APP)
    assert "layout.right === \"picker\"" in src or 'rightPane === "picker"' in src
    # picker 分支里出现 BlockPicker
    idx = src.find("BlockPicker")
    assert idx > 0, "App.tsx 里没有 BlockPicker —— 面板可能被挪走了"


def test_width_comes_from_the_css_variable():
    """右栏宽度只从 `--right-pane-w` 来。

    修法的前提就是这一条：只要变量下发对了，面板就是对的。
    """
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
