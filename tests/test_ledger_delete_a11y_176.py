"""台账删除按钮要有可辨别的对象名和 32×32 点击区（issue #176）。

现象：Chrome 可访问树里五个按钮都叫 delete（台账、工作表、三列），实测宽 26px，
分不清删的是哪一层。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGERS = ROOT / "web" / "src" / "components" / "Ledgers.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_delete_buttons_have_object_specific_names() -> None:
    src = _read(LEDGERS)
    assert 'aria-label={`删除台账 ${l.key.trim() || "（未命名）"}`}' in src
    assert 'aria-label={`删除工作表 ${s.sheetName.trim() || `Sheet${si + 1}`}`}' in src
    assert 'aria-label={`删除列 ${c.label.trim() || c.key.trim() || "（未命名）"}`}' in src


def test_delete_buttons_have_title_tooltips() -> None:
    src = _read(LEDGERS)
    assert 'title={`删除台账 ${l.key.trim() || "（未命名）"}`}' in src
    assert 'title={`删除工作表 ${s.sheetName.trim() || `Sheet${si + 1}`}`}' in src
    assert 'title={`删除列 ${c.label.trim() || c.key.trim() || "（未命名）"}`}' in src


def test_icon_delete_buttons_get_32px_class() -> None:
    src = _read(LEDGERS)
    assert src.count('className="ledger-icon-btn"') == 3, "三个删除按钮都要 32×32 点击区"
    css = _read(CSS)
    i = css.find(".ledger-icon-btn.ant-btn")
    assert i >= 0
    block = css[i: css.find("}", i) + 1]
    assert "min-width: 32px" in block
    assert "min-height: 32px" in block


def test_icon_button_children_render_outlines() -> None:
    """按钮仍是图标按钮（图标 16px 级），不是把文字放进去。"""
    src = _read(LEDGERS)
    assert "icon={<DeleteOutlined />}" in src


def test_sheet_delete_asks_for_confirmation_with_scope() -> None:
    """删除工作表前先确认，并说清是哪张表、在哪个台账、多少列。"""
    src = _read(LEDGERS)
    at = src.index("const removeSheet = ")
    chunk = src[at: at + 1400]
    assert "Modal.confirm" in chunk
    assert "删除工作表「${sheetName}」？" in chunk
    assert "含 ${cols} 列定义" in chunk
    assert "含 ${cols} 列定义" in chunk or "列定义" in chunk
    assert "唯一的工作表" in chunk
