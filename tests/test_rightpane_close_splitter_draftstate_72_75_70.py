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
    i = css.find(selector + " {")
    assert i >= 0, f"没有规则 {selector}"
    j = css.find("}", i)
    return css[i:j + 1]


def test_picker_close_always_lands_on_inspector_empty() -> None:
    src = _read(APP_TSX)
    assert 'panel: currentBlock ? "inspector" : "inspector-empty"' not in src, (
        "picker 的 onClose 又按 currentBlock 分叉了 —— 有选中块时要点两次才能关"
    )
    picker = src.split('<BlockPicker key={profile}', 1)[1].split("}} />", 1)[0]
    callback = picker.split("onClose={() => {", 1)[1]
    assert "hidePane();" in callback
    assert "currentBlock" not in callback
    assert "const hidePane = () => switchPane(paneWidth.canSideBySide, closePanel)" in src


def test_splitter_has_one_hairline_and_tapers_toward_both_ends() -> None:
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
    assert "clip-path: var(--pane-splitter-profile)" in hover
    polygon = _css_block(css, ".pane-splitter").split("--pane-splitter-profile: polygon(", 1)[1].split(")", 1)[0]
    points = [(float(x), float(y)) for x, y in re.findall(r"([\d.]+)%\s+([\d.]+)%", polygon)]
    assert (50, 0) in points and (50, 100) in points, "两端须收到中线"
    right = sorted((y, x) for x, y in points if x >= 50 and y <= 50)
    assert len(right) >= 3 and right[-1][0] == 50
    assert all(x2 > x1 for (_, x1), (_, x2) in zip(right, right[1:], strict=False))
    assert all((100 - x, y) in points and (x, 100 - y) in points for x, y in points)
    assert round((right[-1][1] - 50) * 2 * 8 / 100, 2) == 1.70, "中央可见线宽应为 1.70px（#344）"
    assert "var(--primary" not in hover, "hover 不能再换成主题蓝（#153）"
    assert "mask-image" in hover, "hover 要两端渐隐（#153）"
    assert "var(--ink-tertiary" in hover, "hover 要是淡灰"

    after = _css_block(css, ".pane-splitter:hover::after") if ".pane-splitter:hover::after" in css else ""
    assert "var(--primary-soft" not in after
    assert "var(--primary-halo" not in after


def test_splitter_hit_area_stays_at_least_8px() -> None:
    css = _read(CSS)
    base = _css_block(css, ".pane-splitter")
    assert "flex: 0 0 8px" in base
    assert "::after" in css, "要有整块热区的 hover 反馈层"


def test_splitter_dragging_state_is_distinct_from_hover() -> None:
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
    tsx = _read(SPLITTER)
    css = _read(CSS)
    assert "pane-splitter-grip" not in tsx, "分隔条已不再渲染握把点（#153）"
    assert ".pane-splitter-grip" not in css, "握把样式也应清掉（#153）"


def test_save_reason_no_longer_carries_already_latest() -> None:
    src = _read(APP_TSX)
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith(("*", "/*", "//")))
    assert '"已是最新"' not in code.replace("「已是最新」", ""), (
        "顶栏保存按钮还在把「已是最新」当文案渲染"
    )
    assert "saveBlocked" in src
    assert "saveReason" not in src, "旧名 saveReason 已不再表达「原因」以外的含义"


def test_save_state_is_visible_once_in_the_toolbar() -> None:
    src = _read(APP_TSX)
    assert 'className={`save-state is-saved' in src
    assert 'role="status" title={saveTitle}' in src
    assert "保存修改" in src and "失败重试" in src and "保存中…" in src
    assert 'className={"draft-state"' not in src


def test_ledgers_and_fields_share_the_same_draft_state() -> None:
    for f in (FIELDS, LEDGERS):
        src = _read(f)
        assert 'className={"draft-state"' in src, f"{f.name} 没跟上统一的保存态小字"
        assert '{dirty ? "未保存" : "已保存"}' in src


def test_refresh_success_shows_transient_data_notice() -> None:
    app = _read(APP_TSX)
    assert "previewStatus({" in app
    assert 'refreshFeedback === "updated" ? "已更新"' in _read(APP_TSX.parent / "previewStatus.ts")
    assert "refreshFeedback, hasSamples" in app
    hook = _read(APP_TSX.parent / "useProfile.ts")
    refresh = hook.split("const refreshRealPreview =", 1)[1].split("const refreshSavedStructure =", 1)[0]
    assert refresh.index("if (!fresh.mock)") < refresh.index('setRefreshFeedback("updated")') < refresh.index("return { ok: true")
    assert refresh.count('setRefreshFeedback("updated")') == 1
    assert 'window.setTimeout(() => setRefreshFeedback("idle"), 2400)' in hook
    assert "window.clearTimeout(timer)" in hook


def test_success_status_is_accessible_and_does_not_require_animation() -> None:
    app = _read(APP_TSX)
    assert 'aria-live="polite"><span key={dataLabel}>{dataLabel}</span>' in app
    assert 'aria-label={`数据来源 · ${dataLabel}`}' in app
    assert "animation" not in _css_block(_read(CSS), ".app-header .data-source-trigger")
