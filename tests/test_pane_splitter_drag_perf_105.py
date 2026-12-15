"""右栏分隔条拖拽卡顿（issue #105）。

根因：`usePaneWidth.preview()` 每帧 `setLive(next)` 触发 App 整树重渲染；
同时 `useCanvas` 的 ResizeObserver 在拖动（`.pane-center` 宽度每帧变）时
每次都 `setCanvasBox`，也是每帧一次整树渲染。

修法：
- `preview()` 直接写 `.app-body` 上的 `--right-pane-w` CSS 变量，不触发 React state；
- `useCanvas` 只在 `canvasZoom === "fit"` 时才观察画布尺寸（非 fit 档根本不用 canvasBox）；
- 松手 `commit()` 才落 state + localStorage。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PANE = ROOT / "web" / "src" / "usePaneWidth.ts"
CANVAS = ROOT / "web" / "src" / "useCanvas.ts"
SPLITTER = ROOT / "web" / "src" / "components" / "PaneSplitter.tsx"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_preview_writes_css_variable_instead_of_state() -> None:
    src = _read(PANE)
    # preview 的实参体里不许再出现 setLive —— 那就是每帧整树重渲染的来源
    at = src.find("const preview = useCallback(")
    assert at >= 0
    body = src[at:at + 500]
    assert "setLive" not in body, "preview 里又用 React state 了（#105 的卡顿来源）"
    assert "applyPreviewVar" in body, "preview 要走 CSS 变量直接写"
    assert 'setProperty("--right-pane-w"' in src


def test_end_preview_restores_variable_to_state_value() -> None:
    src = _read(PANE)
    at = src.find("const endPreview = useCallback(")
    assert at >= 0
    body = src[at:at + 500]
    assert "applyPreviewVar" in body, "取消时要把被 preview 改掉的变量写回 state 值"


def test_commit_still_persists_preference() -> None:
    src = _read(PANE)
    assert "window.localStorage.setItem(STORAGE_KEY, String(clamped))" in src
    assert "setPreference(clamped)" in src


def test_canvas_observer_only_runs_in_fit_mode() -> None:
    src = _read(CANVAS)
    at = src.find("new ResizeObserver")
    assert at >= 0
    # 观察者之前必须有 canvasZoom 的 fit 判断
    head = src[:at]
    assert 'if (canvasZoom !== "fit") return;' in head, (
        "非「适宽」档不能观察画布尺寸 —— 拖动分隔条时会每帧 setCanvasBox 触发整树重渲染"
    )
    assert "}, [visible, canvasZoom]);" in src, "effect 依赖要带 canvasZoom，切到 fit 时重新挂观察者"


def test_splitter_still_reports_preview_each_frame() -> None:
    src = _read(SPLITTER)
    assert "onPreview(willCollapse ? minWidth : Math.max(minWidth, raw))" in src
    assert "requestAnimationFrame" in src
