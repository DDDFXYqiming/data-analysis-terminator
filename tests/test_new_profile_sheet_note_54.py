from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODAL = ROOT / "web" / "src" / "components" / "NewProfileModal.tsx"


def _read() -> str:
    assert MODAL.exists(), "缺少 NewProfileModal.tsx"
    return MODAL.read_text(encoding="utf-8")


def test_modal_keeps_sheets_from_inspect_result() -> None:
    src = _read()
    assert "setSheets(result.sheets ?? [])" in src
    assert "setActiveSheet(result.activeSheet ?? null)" in src
    assert "useState<string[]>([])" in src
    assert "useState<string | null>(null)" in src


def test_modal_shows_which_sheet_was_read() -> None:
    src = _read()
    assert "inspect-sheet-note" in src
    idx = src.index("inspect-sheet-note")
    chunk = src[idx:idx + 600]
    assert "个工作表" in chunk and "读的是" in chunk
    assert "activeSheet" in chunk


def test_clear_inspection_resets_sheet_state() -> None:
    src = _read()
    at = src.index("const clearInspection = () => {")
    block = src[at:at + 400]
    assert "setSheets([])" in block
    assert "setActiveSheet(null)" in block
