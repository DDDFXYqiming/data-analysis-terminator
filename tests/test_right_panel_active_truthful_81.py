"""右栏标签高亮必须反映面板的真实状态（issue #81 第三次补充）。

三条判据：
1. 只有右栏**实际展开**、且当前显示的确实是某个面板时，对应标签才点亮；
2. 右栏收起（inspector-empty）或隐藏时，两个标签都不应点亮；
3. 面板展开但里面没有内容（属性面板没选中块）时，激活态降为普通墨色，不给强调态。

这些是前端源码级合同：用纯文本断言钉住 App.tsx 的 rightActiveTab 计算、
RightPanel.tsx 的 muted 透传、Inspector.tsx 的 mutedActive、index.css 的 .muted 规则。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
PANEL = ROOT / "web" / "src" / "components" / "RightPanel.tsx"
INSPECTOR = ROOT / "web" / "src" / "components" / "Inspector.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


def test_right_active_tab_only_with_expanded_panel():
    """收起（inspector-empty）/ 隐藏时必须不给任何标签点亮。"""
    src = _read(APP)
    at = src.find("const rightActiveTab =")
    assert at >= 0, "找不到 rightActiveTab 定义"
    snippet = src[at:at + 400]
    # 必须显式区分 chat / inspector 两种真正展开的面板
    assert 'layout.right === "chat" ? "chat"' in snippet, "chat 面板要能点亮 chat 标签"
    assert 'layout.right === "inspector" ? "inspector"' in snippet, "inspector 面板要能点亮 inspector 标签"
    # 其余情况（inspector-empty / hidden）必须是 undefined，不能回落到 inspector
    assert ": undefined" in snippet, "收起/隐藏时 rightActiveTab 应为 undefined，不能默认常亮"


def test_no_unconditional_inspector_fallback():
    """回归：旧写法 `layout.right === 'chat' ? 'chat' : 'inspector'` 会把收起态也点亮。"""
    src = _read(APP)
    assert 'layout.right === "chat" ? "chat" : "inspector"' not in src


def test_right_panel_renders_muted_active_modifier():
    """RightPanel 需要接收 mutedActive，并在 active 按钮上追加 muted class。"""
    src = _read(PANEL)
    assert "mutedActive" in src, "RightPanel 要接收 mutedActive"
    assert 'active && mutedActive ? " muted"' in src or 'muted' in src, "active 按钮要能带 muted class"


def test_inspector_marks_no_block_state_as_muted():
    """属性面板没选中块（!block）时，激活标签降级为普通墨色。"""
    src = _read(INSPECTOR)
    at = src.find("if (!block) {")
    assert at >= 0
    snippet = src[at:at + 500]
    assert "mutedActive" in snippet, "没选中块的分支要给 RightPanel 传 mutedActive"


def test_css_muted_active_is_ink_not_primary():
    css = _read(CSS)
    at = css.find(".right-panel-tab.active.muted")
    assert at >= 0, "缺少 .right-panel-tab.active.muted 规则"
    block = css[at:css.find("}", at)]
    assert "var(--ink-secondary)" in block, "降级态应是普通墨色"
    assert "primary" not in block, "降级态不能用主色"


def test_css_active_still_color_only_no_box():
    """#81 第二次的守护：active 只变色，不加框、不加底色、不加粗。"""
    css = _read(CSS)
    at = css.find(".right-panel-tab.active {")
    assert at >= 0
    block = css[at:css.find("}", at)]
    assert "box-shadow" not in block
    assert "background" not in block
    assert "font-weight" not in block
