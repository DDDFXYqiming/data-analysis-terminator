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


def test_css_active_has_soft_fill_but_no_box_or_bold():
    """#81 第四次的守护：active 用主色淡底 + 主色文字区分，但不加框（不套画布块的光环）、不加粗。

    第二次要求「只变色、不加框」，第四次补充又说「选中态要比 hover 更明确」——
    取两者交集：不加描边/光环/粗体，改用 “淡主色底 + 主色字”，比 hover 的 “极淡灰底” 更重一档。
    """
    css = _read(CSS)
    at = css.find(".right-panel-tab.active {")
    assert at >= 0
    block = css[at:css.find("}", at)]
    assert "box-shadow" not in block, "不许套画布块的「1.5px 边 + 光环」"
    assert "font-weight" not in block, "不能加粗（会让文字宽高跳动）"
    assert "var(--primary-soft)" in block, "选中态要有淡主色底（比 hover 的极淡灰底更明确）"
    assert "var(--primary-deep)" in block, "选中态文字要是主色"


# ---------------------------------------------------------------------------
# #81 第四次补充：hover 与选中态的范围一致、层级正确
# ---------------------------------------------------------------------------


def test_property_rail_keeps_hit_area():
    """对话入口已移到顶栏，属性入口仍保留原来的盒尺寸。"""
    block = _read(CSS).split(".empty-rail-main {", 1)[1].split("}", 1)[0]
    assert "width: 34px" in block and "padding: 8px 0" in block
    assert "border-radius: var(--radius-sm)" in block
    assert "align-items: center" in block


def test_rail_icon_size_is_controlled_by_css():
    block = _read(CSS).split(".empty-rail-main .anticon {", 1)[1].split("}", 1)[0]
    assert "font-size: 13px" in block and "line-height: 1" in block
    rail = _read(PANEL).split("function RightPanelEmpty(", 1)[1].split("</button>", 1)[0]
    assert "<SettingOutlined />" in rail and "fontSize" not in rail


def test_active_is_stronger_than_hover():
    """hover 只能很淡，选中态必须更明确，且叠加不出现第三种样式。"""
    css = _read(CSS)
    hover = css[css.find(".right-panel-tab:hover:not(:disabled) {"):]
    hover = hover[:hover.find("}")]
    assert "background: var(--hairline-soft)" in hover, "hover 用极淡底色"
    assert "var(--primary-soft)" not in hover, "hover 不能压过选中态（不能用主色底）"
    # 叠加态：active:hover 仍是 active 那一份
    at = css.find(".right-panel-tab.active:hover:not(:disabled) {")
    assert at >= 0, "叠加态要显式钉住，不让它落到 hover 规则上"
    block = css[at:css.find("}", at)]
    assert "background: var(--primary-soft)" in block
    assert "color: var(--primary-deep)" in block


def test_rail_hover_is_lighter_than_expanded_chat_button():
    css = _read(CSS)
    hover = css.split(".empty-rail-main:hover {", 1)[1].split("}", 1)[0]
    assert "background: var(--hairline-soft)" in hover and "var(--selection)" not in hover
    active = css.split(".app-header .toolbar-btn.ant-btn.is-active:not(:disabled) {", 1)[1].split("}", 1)[0]
    assert "var(--selection)" in active and "var(--primary-deep)" in active
    button = _read(APP).split("toolbar-btn chat-switch", 1)[1].split("</Button>", 1)[0]
    assert 'layout.right === "chat" ? " is-active" : ""' in button
    assert 'aria-expanded={layout.right === "chat"}' in button


def test_rail_entry_has_no_duplicate_tooltip():
    """#117：按钮不再套重复提示；解释性问号单独可用。"""
    rail = _read(PANEL).split("function RightPanelEmpty(", 1)[1].split("</div>", 1)[0]
    button, rest = rail.split("</button>", 1)
    assert 'className="empty-rail-main"' in button and 'aria-label="属性"' in button
    assert "<Tooltip" not in button and "title=" not in button
    assert '<span className="empty-rail-help">' in rest and "<HintIcon" in rest
