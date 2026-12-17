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
    block = _block(_read(CSS), ".pane-inspector-empty .ins-empty-text")
    assert "writing-mode: vertical-rl" in block
    assert "line-height: normal" in block, "竖排文字的 line-height 必须是 normal，否则字形被挤出中轴"
    assert "line-height: 1;" not in block


def test_rail_buttons_still_keep_icon_line_height_tight() -> None:
    css = _read(CSS)
    at = css.find(".empty-rail-main {\n  font-size: 10.5px;")
    if at < 0:
        at = css.find(".empty-rail-main {")
    assert at >= 0
    block = css[at:css.find("}", at)]
    assert "line-height: 1;" in block, "按钮上的 line-height: 1 要保留"


def test_rail_property_label_keeps_the_shared_vertical_text_rule() -> None:
    panel = _read(PANEL).split("function RightPanelEmpty(", 1)[1].split("</button>", 1)[0]
    assert 'className="empty-rail-main"' in panel
    assert '<span className="ins-empty-text">属性</span>' in panel
    assert _read(CSS).count(".pane-inspector-empty .ins-empty-text") == 1
