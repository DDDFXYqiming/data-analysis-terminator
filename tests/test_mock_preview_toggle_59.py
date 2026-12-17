"""#59 / #205：选择示例不触发真实计算，显式取数不受预览来源限制。"""


from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "web" / "src" / "api.ts"
PROFILE = ROOT / "web" / "src" / "useProfile.ts"
EDITOR = ROOT / "web" / "src" / "useEditorStructure.tsx"
APP = ROOT / "web" / "src" / "App.tsx"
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
    assert "fetchOpeningPreview(profile, mockPreview)" in prof


def test_data_menu_has_one_selection_and_two_explicit_choices() -> None:
    app = _read(APP)
    menu = app.split('classNames={{ root: "data-source-menu" }}', 1)[1].split("</Dropdown>", 1)[0]
    assert 'selectedKeys: [mockPreview ? "sample" : "real"]' in menu
    assert "onClick: () => setMockPreview(false)" in menu
    assert "onClick: () => setMockPreview(true)" in menu
    assert "autoFocus" in app.split('classNames={{ root: "data-source-menu" }}', 1)[0].rsplit("<Dropdown", 1)[1]
    assert "最近成功 · {successLabel}" in menu and "{dataLabel}" in menu


def test_explicit_refresh_is_real() -> None:
    editor = _read(EDITOR)
    assert "refreshRealPreview(true)" in editor
    assert "fetchPreview(profile, false, false" not in editor
    profile = _read(PROFILE)
    refresh = profile.split("const refreshRealPreview =", 1)[1].split("const refreshSavedStructure =", 1)[0]
    assert "fetchPreview(profile, force, false, false)" in refresh
    structure = profile.split("const refreshSavedStructure =", 1)[1].split("const invalidateRealPreview =", 1)[0]
    assert "fetchPreview(profile, false, true, mockPreview, Boolean(previous && !previous.stale))" in structure
    assert "forgetRealPreview" in structure
    verified = structure.split("if (previous && !previous.stale && fresh.previewReused && !mockPreview)", 1)[1]
    assert "storeRealPreview" in verified
    assert 'query.set("reuse", "true")' in _read(API).split("if (reuse && structure && !mock)", 1)[1]


def test_source_details_remain_available_from_the_same_button() -> None:
    app = _read(APP)
    assert "最近成功 · {successLabel}" in app
    assert "{previewError}" in app and "{dataNote}" in app
    assert "onClick: () => refreshPreview?.()" in app
    assert 'data-sample-page={samplePage ? "" : undefined}' in app


def test_source_trigger_does_not_shift_toolbar_when_status_changes() -> None:
    rule = _read(CSS).split(".app-header .data-source-trigger {", 1)[1].split("}", 1)[0]
    assert "width: 166px" in rule and "flex: 0 0 166px" in rule
