"""顶栏「示例数据预览」开关（issue #59）。

现象：后端支持 `?mock=true`，但前端从不发送，没有一键切换真实/模拟数据的入口；
数据源没准备好时用户想先看版式做不到。

改法：
- 顶栏加「示例数据预览」checkbox，状态落 localStorage（`dat.mockPreview`）；
- 打开时所有 preview 请求带 `mock=true`（fetchPreview 第 4 参），整份响应用示例数据、不碰 ES；
- 关闭回到正常模式（结构预览 structure=true / 真实取数）；
- mock 提示条区分「用户自己开的开关」和「取数失败降级」，前者不显示「取数失败」、不显示「取真实数据」。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "web" / "src" / "api.ts"
PROFILE = ROOT / "web" / "src" / "useProfile.ts"
EDITOR = ROOT / "web" / "src" / "useEditorStructure.tsx"
APP = ROOT / "web" / "src" / "App.tsx"
NOTICE = ROOT / "web" / "src" / "components" / "MockNotice.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_fetch_preview_accepts_mock_flag() -> None:
    api = _read(API)
    assert "  mock = false," in api
    assert 'query.set("mock", "true")' in api
    assert "refresh || structure || mock" in api, "mock 请求不能读缓存"


def test_toggle_state_persists_in_localstorage() -> None:
    prof = _read(PROFILE)
    assert 'localStorage.getItem("dat.mockPreview")' in prof
    assert 'localStorage.setItem("dat.mockPreview"' in prof
    assert "mockPreview, setMockPreview" in prof
    assert "fetchPreview(profile, false, !mockPreview, mockPreview)" in prof


def test_header_has_mock_toggle_wired_to_preview() -> None:
    app = _read(APP)
    assert 'className="mock-preview-toggle"' in app
    assert 'aria-label="用示例数据预览"' in app
    assert "checked={mockPreview}" in app
    assert "setMockPreview(e.target.checked)" in app


def test_preview_refresh_uses_mock_flag() -> None:
    ed = _read(EDITOR)
    assert "fetchPreview(profile, force, false, mockPreview)" in ed
    assert "!mockPreview" in ed, "关掉开关要回到 structure=true"


def test_notice_distinguishes_user_chosen_mock_from_failure() -> None:
    notice = _read(NOTICE)
    assert "请求显式要求 mock" in notice
    assert "isMockChosen" in notice
    assert "当前是示例数据预览" in notice
    assert "onRefresh && !isMockChosen" in notice, "用户自己开的 mock 不显示「取真实数据」"


def test_toggle_css_defined() -> None:
    css = _read(CSS)
    assert ".mock-preview-toggle {" in css
    assert ".mock-preview-toggle input {" in css
