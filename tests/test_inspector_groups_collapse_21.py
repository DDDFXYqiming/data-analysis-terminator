"""属性面板：默认只展开「常改」两组，顶部给出「待保存 N 处」（issue #21）。

现象：选中块后出现约十个控件、分四组，全部即时生效，没有「应用」按钮；
用户随手改了个下拉，画布就变了，不知道存没存。

改法：
- `Group` 支持折叠（`collapsible`）：常改的「数据源」「显示」保持不折叠，
  字段映射、图表选项、表下注释、列定义、条目默认折叠，点标题展开；
- `useDraftOps` 暴露 `changeCount`（撤销栈长度 = 本会话里还没保存的改动步数），
  `useEditorStructure` 透出，App 传给 `Inspector` 的 `unsavedCount`；
- Inspector 顶部 `ins-block-info` 里、当 `unsavedCount > 0` 时显示「待保存 N 处」。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSPECTOR = ROOT / "web" / "src" / "components" / "Inspector.tsx"
APP = ROOT / "web" / "src" / "App.tsx"
OPS = ROOT / "web" / "src" / "useDraftOps.ts"
STRUCT = ROOT / "web" / "src" / "useEditorStructure.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_group_supports_collapsing() -> None:
    src = _read(INSPECTOR)
    assert "collapsible = false" in src
    assert "defaultOpen = true" in src
    assert 'className="ins-group-title ins-group-toggle"' in src
    assert "aria-expanded={open}" in src


def test_only_non_common_groups_collapsed_by_default() -> None:
    src = _read(INSPECTOR)
    for title in ("字段映射", "图表选项", "表下注释", "列定义", "条目"):
        group = src.split(f'title="{title}"', 1)[1].split(">", 1)[0]
        assert "collapsible" in group
        assert "defaultOpen={false}" in group
    # 常改两组（数据源 / 显示）不能带 collapsible
    for title in ('title="数据源"', 'title="显示"'):
        i = src.index(title)
        chunk = src[i:i + 200]
        assert "collapsible" not in chunk and "defaultOpen" not in chunk


def test_draft_ops_exposes_change_count() -> None:
    ops = _read(OPS)
    assert "const [changeCount, setChangeCount] = useState(0)" in ops
    assert "setChangeCount(undoStack.current.length)" in ops
    assert "changeCount," in ops


def test_structure_and_app_wire_unsaved_count() -> None:
    struct = _read(STRUCT)
    assert "changeCount: draftOps.changeCount" in struct
    app = _read(APP)
    assert "changeCount," in app
    assert "unsavedCount={changeCount}" in app


def test_inspector_renders_pending_badge_only_when_positive() -> None:
    src = _read(INSPECTOR)
    assert "unsavedCount = 0" in src
    assert "{unsavedCount > 0 && (" in src
    assert "待保存 {unsavedCount} 处" in src


def test_css_has_toggle_and_badge_styles() -> None:
    css = _read(CSS)
    assert ".ins-group-toggle" in css
    assert ".ins-group-caret" in css
    assert ".ins-unsaved" in css
    assert "var(--primary-soft)" in css.split(".ins-unsaved")[1][:200]
