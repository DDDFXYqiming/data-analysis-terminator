"""分隔条 hover 态改成淡灰渐隐细条（issue #153）。

现象：右栏分隔条 hover / 聚焦 / 拖拽时整条变 2px 主题蓝竖线 + 两侧淡紫底 + 蓝色握把，
太重。

期望：
- 常态：一条普通分区细线，不要中间握把小点
- 悬停 / 聚焦 / 拖拽中：淡灰、中间稍粗、向上下两端渐细到看不见
- 不要蓝色 / 紫色，不要整片淡紫底
- 可抓热区仍至少 8px 宽，指针仍是左右箭头
- 拖到收起阈值时的红色警示保留
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "web" / "src" / "index.css"
SPLITTER = ROOT / "web" / "src" / "components" / "PaneSplitter.tsx"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def _css_block(css: str, selector: str) -> str:
    i = css.find(selector + " {")
    assert i >= 0, f"没有规则 {selector}"
    j = css.find("}", i)
    return css[i : j + 1]


def test_hover_is_soft_grey_not_primary_and_fades() -> None:
    css = _read(CSS)
    i = css.find(".pane-splitter:hover::before")
    assert i > 0
    block = css[i : css.find("}", i) + 1]
    assert "var(--primary" not in block, "hover 不能再用主题蓝"
    assert "var(--ink-tertiary" in block or "var(--ink-secondary" in block
    assert "mask-image" in block, "两端渐隐"
    assert "clip-path" in block, "中间稍粗、两端更细"


def test_no_purple_wash_on_hover_or_drag() -> None:
    css = _read(CSS)
    assert ".pane-splitter:hover::after" not in css
    assert ".pane-splitter:focus-visible::after" not in css
    assert ".pane-splitter.is-dragging::after" not in css or "var(--primary-halo" not in css
    assert "var(--primary-soft" not in css[css.find(".pane-splitter::after"):css.find(".pane-splitter::after") + 400]


def test_dragging_is_grey_and_faded_too() -> None:
    css = _read(CSS)
    i = css.find(".pane-splitter.is-dragging::before")
    assert i > 0
    block = css[i : css.find("}", i) + 1]
    assert "var(--primary" not in block
    assert "mask-image" in block and "clip-path" in block


def test_no_grip_dot_anywhere() -> None:
    tsx = _read(SPLITTER)
    css = _read(CSS)
    assert "pane-splitter-grip" not in tsx
    assert ".pane-splitter-grip" not in css


def test_will_collapse_still_red_and_full() -> None:
    css = _read(CSS)
    i = css.find(".pane-splitter.will-collapse::before")
    assert i > 0
    block = css[i : css.find("}", i) + 1]
    assert "var(--destructive" in block
    assert "clip-path: none" in block and "mask-image: none" in block


def test_hit_area_and_cursor_unchanged() -> None:
    css = _read(CSS)
    base = _css_block(css, ".pane-splitter")
    assert "flex: 0 0 8px" in base
    assert "cursor: url(\"data:image/svg+xml," in base
    assert ", col-resize;" in base
