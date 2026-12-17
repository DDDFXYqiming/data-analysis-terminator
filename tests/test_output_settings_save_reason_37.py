from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_SETTINGS = ROOT / "web" / "src" / "components" / "OutputSettings.tsx"
CSS = ROOT / "web" / "src" / "components" / "OutputSettings.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_footer_is_custom_and_keeps_both_buttons() -> None:
    src = _read(OUTPUT_SETTINGS)
    assert "footer={() => (" in src, "弹窗要用自绘 footer"
    assert 'className="output-modal-footer"' in src
    assert "output-modal-actions" in src
    assert ">取消</Button>" in src
    assert "保存设置" in src


def test_save_button_still_disabled_without_changes_or_with_invalid() -> None:
    src = _read(OUTPUT_SETTINGS)
    assert "disabled={!dirty || !!invalid}" in src, "禁用条件没变"

def test_reason_shown_when_disabled() -> None:
    src = _read(OUTPUT_SETTINGS)
    assert "output-save-reason" in src
    assert "没有改动，改完任意一项后「保存设置」才可用" in src
    assert "{invalid ||" in src, "invalid 时显示具体原因"


def test_reason_hidden_when_saving() -> None:
    src = _read(OUTPUT_SETTINGS)
    assert "!saving && (invalid || !dirty)" in src


def test_css_has_footer_layout() -> None:
    css = _read(CSS)
    assert ".output-modal-footer" in css
    assert ".output-save-reason" in css
    assert ".output-modal-actions" in css
