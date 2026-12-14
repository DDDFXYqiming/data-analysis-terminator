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


def _pane_call(src: str) -> str:
    m = re.search(r"const paneWidth = usePaneWidth\((.*?)\);", src, re.S)
    assert m, "没找到 `const paneWidth = usePaneWidth(...)` —— 这段可能被重构了，先确认"
    return m.group(1)


# ------------------------------------------------------------------ 核心判据


def test_empty_state_is_not_expanded():
    """空态竖条不能被当成展开态。"""
    call = _pane_call(_read(APP))
    assert '"inspector-empty"' in call, (
        "`usePaneWidth` 的实参要排掉 `inspector-empty` —— 空态竖条只占 44px，"
        "但 `--right-pane-w` 会停在展开值，缩放坞因此浮在画布中部（#544）"
    )


def test_picker_still_expands():
    """#399：picker 打开时必须算展开，面板不能塌成 44px。

    #532 后判据改看 `layout.right` 的实际可见性 —— picker 在有选中章节时
    保持 `"picker"`（映射成 `inspector-empty` 只发生在没有画布落点时，
    那时渲染的本来就是 44px 竖条），`!== "inspector-empty"` 依然为真。
    """
    call = _pane_call(_read(APP))
    assert '"picker"' not in call, (
        "判据不许把 picker 本身当收起 —— 打开添加块面板恰恰说明用户要用右栏，"
        "塌成 44px 就是 #399"
    )
    assert 'layout.right !== "inspector-empty"' in call


def test_still_gated_on_editor_body_tab():
    """issue #532 后：右栏不再绑 body 页，`expanded` 跟随 `layout.right` 实际可见性。"""
    call = _pane_call(_read(APP))
    assert 'view === "editor"' in call
    assert 'layout.right !== "hidden"' in call
    assert 'layout.right !== "inspector-empty"' in call
    assert 'editorTab === "body"' not in call, (
        "右栏又绑回 body 页了 —— 台账/数据结构页的对话会再消失（#532）"
    )


def test_layout_right_still_maps_picker_without_section_to_empty():
    """记录 `layout.right` 那个会「污染」判据的分支。

    如果哪天这段改了（比如 picker 未选中章节时不再返回 inspector-empty），
    上面 `test_picker_still_expands` 的理由就要重看。
    #532 后 picker 在非画布页也落回竖条（加块只能往画布小节里加）。
    """
    src = _read(APP)
    m = re.search(r"right:\s*view === \"editor\"[\s\S]*?:\s*\"hidden\",", src)
    assert m, "没找到 `layout.right` 的定义"
    expr = m.group(0)
    assert 'rightPane === "picker"' in expr
    assert "!activeSec" in expr
    assert '"inspector-empty"' in expr


# ---------------------------------------------------------------- 宽度语义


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
