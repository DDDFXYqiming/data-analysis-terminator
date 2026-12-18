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


def _data_menu() -> tuple[str, str]:
    app = _read(APP)
    dropdown, menu = app.split('classNames={{ root: "data-source-menu" }}', 1)
    return dropdown.rsplit("<Dropdown", 1)[1], menu.split("</Dropdown>", 1)[0]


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
    dropdown, menu = _data_menu()
    assert 'selectedKeys: [mockPreview ? "sample" : "real"]' in menu
    assert "onClick: () => setMockPreview(false)" in menu
    assert "onClick: () => setMockPreview(true)" in menu
    assert "autoFocus" in dropdown
    assert 'aria-label={`数据来源 · ${dataLabel}`}' in menu


def test_explicit_refresh_is_real() -> None:
    editor = _read(EDITOR)
    handler = editor.split("const handleRefreshPreview =", 1)[1].split("const reorderChapters =", 1)[0]
    assert "force = false, reuseOnly = false" in handler
    assert "refreshRealPreview(true, reuseOnly)" in handler
    assert "refreshSavedStructure()" in handler
    assert "fetchPreview(" not in handler
    assert "() => handleRefreshPreview(true)" in _read(APP)
    profile = _read(PROFILE)
    refresh = profile.split("const refreshRealPreview =", 1)[1].split("const refreshSavedStructure =", 1)[0]
    assert "fetchPreview(profile, force, false, false, false, previewKey, poll.signal)" in refresh
    structure = profile.split("const refreshSavedStructure =", 1)[1].split("const invalidateRealPreview =", 1)[0]
    assert "fetchPreview(profile, false, true, mockPreview, Boolean(previous && !previous.stale))" in structure
    assert "forgetRealPreview" in structure
    verified = structure.split("if (previous && !previous.stale && fresh.previewReused && !mockPreview)", 1)[1]
    assert "storeRealPreview" in verified
    assert 'query.set("reuse", "true")' in _read(API).split("if (reuse && structure && !mock)", 1)[1]


def test_load_previous_preview_uses_only_compatible_cache() -> None:
    _, menu = _data_menu()
    reuse = menu.split('{ key: "reuse"', 1)[1].split('{ type: "divider"', 1)[0]
    assert "载入上次取数结果" in reuse
    assert "handleRefreshPreview(true, true)" in reuse
    profile = _read(PROFILE)
    refresh = profile.split("const refreshRealPreview =", 1)[1].split("const refreshSavedStructure =", 1)[0]
    assert "reuseOnly ? fetchPreview(profile, false, true, false, true)" in refresh
    missing_cache = refresh.split("if (reuseOnly && !fresh.previewReused)", 1)[1].split("sharedPreviewRetry.current = null", 1)[0]
    assert "return { ok: false" in missing_cache and "dispatch(" not in missing_cache


def test_source_details_remain_available_from_the_same_button() -> None:
    _, menu = _data_menu()
    note = menu.split('{ key: "note"', 1)[1].split("</Dropdown>", 1)[0]
    assert "最近载入 · {successLabel}" in note
    assert "{previewError}" in note and "{dataNote}" in note
    assert "onClick: () => refreshPreview?.()" in menu
    assert 'data-sample-page={samplePage ? "" : undefined}' in _read(APP)


def test_source_trigger_does_not_shift_toolbar_when_status_changes() -> None:
    rule = _read(CSS).split(".app-header .data-source-trigger {", 1)[1].split("}", 1)[0]
    assert "width: 166px" in rule and "flex: 0 0 166px" in rule
