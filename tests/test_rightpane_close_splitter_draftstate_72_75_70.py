"""右栏 × 一次关闭、分隔条三层状态、草稿保存态从按钮里拆出来（#72 / #75 / #70）。

## #72 —— 右栏 × 要点两次

在「添加块」面板里点 ×：有选中块时 `onClose` 把右栏切回 `inspector`（属性），
要点第二次才关。改成直接落 `inspector-empty`，和其他面板的 `closePanel` 同口径。

## #75 —— 分隔条没有 hover 反馈、指针闪、线太细（视觉口径已被 #153 取代）

- 平时 1px 发丝线（`--hairline`），可抓热区 8px（`.pane-splitter` 的 `flex: 0 0 8px`）
- hover / 聚焦 / 拖拽：淡灰、中间稍粗、上下两端渐隐（#153 改；不再主题蓝、不铺淡紫底）
- 常态不要握把点；拖到收起阈值时可保留红色警示
- 指针：自带 SVG 左右箭头（data URI），而不是会让系统来回换色的 `col-resize`

## #70 —— 「已是最新」长得像按钮、含义不明

`saveReason` 原来末尾挂着「已是最新」，被顶栏保存按钮当作文案和 title 渲染，
按钮变成灰色、写着状态 —— 既像按钮又不是操作，还分不清「最新」指草稿还是数据。
拆开：草稿保存态（标题旁小字 `已保存/未保存`）+ 取数后短暂状态 `已更新`。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_TSX = ROOT / "web" / "src" / "App.tsx"
CSS = ROOT / "web" / "src" / "index.css"
SPLITTER = ROOT / "web" / "src" / "components" / "PaneSplitter.tsx"
STRUCT = ROOT / "web" / "src" / "useEditorStructure.tsx"
FIELDS = ROOT / "web" / "src" / "components" / "FieldsTab.tsx"
LEDGERS = ROOT / "web" / "src" / "components" / "Ledgers.tsx"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def _css_block(css: str, selector: str) -> str:
    """取某个选择器的那一条规则（到配对的 } 为止）。"""
    i = css.find(selector + " {")
    assert i >= 0, f"没有规则 {selector}"
    j = css.find("}", i)
    return css[i:j + 1]


# ---------------------------------------------------------------- #72

def test_picker_close_always_lands_on_inspector_empty() -> None:
    """#72：添加块面板的 × 不能因为选中过块就切回属性页。"""
    src = _read(APP_TSX)
    assert 'panel: currentBlock ? "inspector" : "inspector-empty"' not in src, (
        "picker 的 onClose 又按 currentBlock 分叉了 —— 有选中块时要点两次才能关"
    )
    # #236 统一通过带动效的 hidePane 关闭；只检查 picker 的回调，不借相邻面板过关。
    picker = src.split('<BlockPicker key={profile}', 1)[1].split("}} />", 1)[0]
    callback = picker.split("onClose={() => {", 1)[1]
    assert "hidePane();" in callback
    assert "currentBlock" not in callback
    assert "const hidePane = () => switchPane(paneWidth.canSideBySide, closePanel)" in src


def test_picker_close_matches_other_panels() -> None:
    """三个面板的 × 落到同一处：closePanel 也是 inspector-empty（见 useEditorSelection）。"""
    sel = _read(ROOT / "web" / "src" / "useEditorSelection.ts")
    assert 'panel: "inspector-empty"' in sel


# ---------------------------------------------------------------- #75

def test_splitter_has_one_hairline_and_tapers_toward_both_ends() -> None:
    """#238：悬停时以 8px 为绘制区，实际线宽由轮廓而非整块宽度决定。"""
    css = _read(CSS)
    base = _css_block(css, ".pane-splitter::before")
    assert "width: 1px" in base, "平时必须是 1px 细线"
    assert "var(--hairline" in base

    i = css.find(".pane-splitter:hover::before")
    assert i > 0, "hover 没有换色/加粗规则"
    hover = css[i:css.find("}", i) + 1]
    assert "border-left: 0" in _css_block(css, ".pane-inspector")
    assert ".pane-splitter:focus-visible::before" in hover
    assert "width: 8px" in hover and "left: 0" in hover
    polygon = hover.split("clip-path: polygon(", 1)[1].split(")", 1)[0]
    points = [(float(x), float(y)) for x, y in re.findall(r"([\d.]+)%\s+([\d.]+)%", polygon)]
    assert (50, 0) in points and (50, 100) in points, "两端须收到中线"
    right = sorted((y, x) for x, y in points if x >= 50 and y <= 50)
    assert len(right) >= 3 and right[-1][0] == 50
    assert all(x2 > x1 for (_, x1), (_, x2) in zip(right, right[1:], strict=False))
    assert all((100 - x, y) in points and (x, 100 - y) in points for x, y in points)
    assert 2 < (right[-1][1] - 50) * 2 * 8 / 100 < 4, "中间可见线宽应为 2 至 4px"
    assert "var(--primary" not in hover, "hover 不能再换成主题蓝（#153）"
    assert "mask-image" in hover, "hover 要两端渐隐（#153）"
    assert "var(--ink-tertiary" in hover, "hover 要是淡灰"

    # 整块热区不许再铺淡紫底
    after = _css_block(css, ".pane-splitter:hover::after") if ".pane-splitter:hover::after" in css else ""
    assert "var(--primary-soft" not in after
    assert "var(--primary-halo" not in after


def test_splitter_hit_area_stays_at_least_8px() -> None:
    css = _read(CSS)
    base = _css_block(css, ".pane-splitter")
    assert "flex: 0 0 8px" in base
    assert "::after" in css, "要有整块热区的 hover 反馈层"


def test_splitter_dragging_state_is_distinct_from_hover() -> None:
    """#153：拖拽态仍是独立状态，但也是淡灰渐隐，不再主题蓝。"""
    tsx = _read(SPLITTER)
    css = _read(CSS)
    assert "dragging" in tsx, "拖拽中要有独立状态"
    assert "is-dragging" in tsx
    i = css.find(".pane-splitter.is-dragging::before")
    assert i > 0
    drag = css[i:css.find("}", i) + 1]
    assert "var(--primary" not in drag, "拖拽中不能再变主题蓝（#153）"
    assert "var(--ink-" in drag, "拖拽中应为淡灰"
    assert "mask-image" in drag, "拖拽中也应两端渐隐"
    assert ".pane-splitter.is-dragging::after" not in css, "拖拽中不再铺淡紫底"


def test_splitter_pointer_is_custom_svg_not_plain_col_resize() -> None:
    css = _read(CSS)
    base = _css_block(css, ".pane-splitter")
    assert "cursor: col-resize" not in base.replace("col-resize;", "").split("url(")[0], (
        "仍然是纯系统 col-resize 光标"
    )
    assert "cursor: url(\"data:image/svg+xml," in base, "要用自带 SVG 左右箭头，避免系统黑白切换"
    assert ", col-resize;" in base, "SVG 加载不出来时要有兜底"


def test_splitter_has_no_grip_dot_by_default() -> None:
    """#153：常态就是一条普通分区细线，不要中间那个握把小点。"""
    tsx = _read(SPLITTER)
    css = _read(CSS)
    assert "pane-splitter-grip" not in tsx, "分隔条已不再渲染握把点（#153）"
    assert ".pane-splitter-grip" not in css, "握把样式也应清掉（#153）"


# ---------------------------------------------------------------- #70

def test_save_reason_no_longer_carries_already_latest() -> None:
    """「已是最新」不能继续挂在保存按钮的文案上。"""
    src = _read(APP_TSX)
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith(("*", "/*", "//")))
    assert '"已是最新"' not in code.replace("「已是最新」", ""), (
        "顶栏保存按钮还在把「已是最新」当文案渲染"
    )
    assert "saveBlocked" in src
    assert "saveReason" not in src, "旧名 saveReason 已不再表达「原因」以外的含义"


def test_draft_state_text_sits_next_to_title() -> None:
    src = _read(APP_TSX)
    assert 'className={"draft-state"' in src
    assert '{dirty ? "未保存" : "已保存"}' in src
    # 放在 .section-heading 里、canvas-title 附近
    i = src.find('className="section-heading"')
    assert 0 < i
    chunk = src[i:i + 1200]
    assert "canvas-title" in chunk and "draft-state" in chunk


def test_ledgers_and_fields_share_the_same_draft_state() -> None:
    for f in (FIELDS, LEDGERS):
        src = _read(f)
        assert 'className={"draft-state"' in src, f"{f.name} 没跟上统一的保存态小字"
        assert '{dirty ? "未保存" : "已保存"}' in src


def test_refresh_success_shows_transient_data_notice() -> None:
    app = _read(APP_TSX)
    assert "previewStatus({" in app
    assert 'refreshFeedback === "updated" ? "已更新"' in _read(APP_TSX.parent / "previewStatus.ts")
    assert "feedback={refreshFeedback}" in app
    hook = _read(APP_TSX.parent / "useProfile.ts")
    refresh = hook.split("const refreshRealPreview =", 1)[1].split("const rememberRealPreview =", 1)[0]
    assert refresh.index("if (!fresh.mock)") < refresh.index('setRefreshFeedback("updated")') < refresh.index("return { ok: true")
    assert refresh.count('setRefreshFeedback("updated")') == 1
    assert 'window.setTimeout(() => setRefreshFeedback("idle"), 2400)' in hook
    assert "window.clearTimeout(timer)" in hook


def test_success_status_is_accessible_and_does_not_require_animation() -> None:
    notice = _read(APP_TSX.parent / "components" / "MockNotice.tsx")
    success = notice.split('if (feedback === "updated")', 1)[1].split("return (", 1)[1].split(");", 1)[0]
    assert 'className="mock-notice is-update-ok" role="status"' in success
    assert "已更新" in success and "button" not in success
    css = _read(CSS)
    for selector in (".mock-notice", ".mock-notice.is-update-ok"):
        assert "animation" not in _css_block(css, selector)
