"""右栏收起后的窄条：图标与竖排文字共轴（issue #144）。

现象：44px 窄条上「属性」「对话」两组都是图标在上、竖排文字在下，文字看着整体偏右。

根因：窄轨按钮 `.empty-rail-main` / `.empty-rail-btn` 上写了 `line-height: 1`（为了让图标
不被行高撑开），这条规则被竖排文字继承。竖排模式下 **line box 的宽度 = line-height**，
10.5px 的行盒装不下 12.67px 宽的字形，墨迹就被挤向一侧（实测偏右 0.5~1px），而图标仍然居中，
于是两者不在同一条中轴上。

改法：给 `.pane-inspector-empty .ins-empty-text` 显式 `line-height: normal` —— 行盒按字形
宽度对称展开（14px），图标与竖排文字的几何中心回到同一条竖线。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "web" / "src" / "index.css"
PANEL = ROOT / "web" / "src" / "components" / "RightPanel.tsx"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def _block(css: str, selector: str) -> str:
    at = css.find(selector + " {")
    assert at >= 0, f"找不到规则 {selector}"
    return css[at:css.find("}", at) + 1]


def test_vertical_rail_text_uses_normal_line_height() -> None:
    """竖排文字的 line box 宽度就是 line-height，写死成字号会把字形挤偏。"""
    block = _block(_read(CSS), ".pane-inspector-empty .ins-empty-text")
    assert "writing-mode: vertical-rl" in block
    assert "line-height: normal" in block, "竖排文字的 line-height 必须是 normal，否则字形被挤出中轴"
    assert "line-height: 1;" not in block


def test_rail_buttons_still_keep_icon_line_height_tight() -> None:
    """按钮本身仍要 line-height: 1（图标不该被行高撑开）—— 修的是文字，不是按钮。"""
    css = _read(CSS)
    at = css.find(".empty-rail-main {\n  font-size: 10.5px;")
    if at < 0:
        at = css.find(".empty-rail-main {")
    assert at >= 0
    block = css[at:css.find("}", at)]
    assert "line-height: 1;" in block, "按钮上的 line-height: 1 要保留"


def test_rail_property_label_keeps_the_shared_vertical_text_rule() -> None:
    """对话入口已移至顶栏；窄轨只保留属性入口。"""
    panel = _read(PANEL).split("function RightPanelEmpty(", 1)[1].split("</button>", 1)[0]
    assert 'className="empty-rail-main"' in panel
    assert '<span className="ins-empty-text">属性</span>' in panel
    assert _read(CSS).count(".pane-inspector-empty .ins-empty-text") == 1
