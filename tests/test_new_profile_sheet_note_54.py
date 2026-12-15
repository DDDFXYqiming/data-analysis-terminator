"""新建档案「从 Excel / CSV 提取字段」时，直接说出读的是哪张工作表（issue #54）。

现象：多工作表 Excel 只读第一张，新建档案的读表流程不告诉用户读的是哪张；
读出来的字段是另一张表的，用户不会想到是工作表问题。

后端 `/api/data/inspect` 早已返回 `sheets` 和 `activeSheet`，前端 `NewProfileModal`
的 `readFile` 拿到了却没展示。

改法（`web/src/components/NewProfileModal.tsx`）：
- 加 `sheets` / `activeSheet` 两个 state，`readFile` 成功时从 `result` 里存；
- 读表成功后、字段列表上方，显示一行 `.inspect-note.inspect-sheet-note`：
  多表时「这个文件有 N 个工作表，读的是「X」。需要别的工作表，先在 Excel 里把它挪到第一张。」
  单表时「读的是工作表「X」。」；
- `clearInspection` 一并清掉这两个 state（重新选文件 / 换模式时不留旧提示）。
"""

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
