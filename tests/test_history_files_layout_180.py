"""历史报告文件列表用共享列轨道，操作列不再随文件名漂移（issue #180）。

现象：同一报告里几个文件按内容宽度逐行排版，操作列位置随文件名移动，右侧大片留白，
多个操作都只叫「预览」「下载」。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "web" / "src" / "components" / "HistoryReports.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_history_rows_use_shared_grid_columns() -> None:
    css = _read(CSS)
    i = css.find(".history-file-row {")
    assert i >= 0
    block = css[i: css.find("}", i) + 1]
    assert "display: grid" in block
    assert "grid-template-columns: minmax(0, 1fr) 76px minmax(96px, auto)" in block


def test_size_column_is_right_aligned_and_has_header() -> None:
    css = _read(CSS)
    i = css.find(".history-file-col-size {")
    assert i >= 0
    block = css[i: css.find("}", i) + 1]
    assert "text-align: right" in block
    tsx = _read(HISTORY)
    assert "history-file-head" in tsx
    assert "history-file-col-size" in tsx


def test_file_type_icons_are_line_icons_16px() -> None:
    tsx = _read(HISTORY)
    for name in ("FileExcelOutlined", "FileMarkdownOutlined", "FileTextOutlined", "FileOutlined"):
        assert name in tsx, f"缺少 {name}"
    css = _read(CSS)
    i = css.find(".history-file-icon {")
    assert i >= 0
    block = css[i: css.find("}", i) + 1]
    assert "font-size: 16px" in block


def test_long_names_can_be_read_and_actions_are_distinct() -> None:
    tsx = _read(HISTORY)
    assert 'title={file.name}' in tsx, "长文件名可悬停看全名"
    assert 'aria-label={`${open ? "收起预览" : "预览"} ${file.name}`}' in tsx
    assert 'aria-label={`下载 ${file.name}`}' in tsx


def test_preview_keeps_which_file_it_belongs_to() -> None:
    tsx = _read(HISTORY)
    assert "history-file-preview" in tsx
    assert "history-file-preview-name" in tsx
    assert "is-open" in tsx


def test_narrow_screen_wraps_secondary_info() -> None:
    css = _read(CSS)
    i = css.find("@media (max-width: 560px) {")
    assert i >= 0
    chunk = css[i: i + 900]
    assert ".history-file-row" in chunk
    assert "grid-template-columns: minmax(0, 1fr) auto" in chunk
