"""台账工作表「长什么样」的就地预览（issue #31）。

现象：台账里唯一能看数据效果的方式是点顶部「试跑看前 5 行」，而且结果表格
**没有任何样式**（`.dry-run-*` 类在样式表里一个都没定义，表头 padding 1px、
零边框），几张表挤成一团 —— 用户看不出自己配出来的 Excel 长什么样。

改法：
- 每张工作表卡片底部给「看这张表长什么样」，结果就地渲染在这张卡片里；
- 表头用**显示名**（用户配的就是它），没填显示名的列退回字段名并点名提示；
- 试跑后再改配置不清空结果，改挂「配置已改，点上面的按钮重新取一次」，避免让人
  把旧结果当成新的；
- 补 `.sheet-preview*` 样式（发丝线边框、灰底表头）。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGERS = ROOT / "web" / "src" / "components" / "Ledgers.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_sheet_card_has_inline_preview_entry() -> None:
    src = _read(LEDGERS)
    assert "看这张表长什么样" in src, "每张工作表要有就地预览入口"
    assert "<SheetPreviewTable" in src
    assert "sheet-preview-empty" in src


def test_preview_headers_use_display_names() -> None:
    src = _read(LEDGERS)
    assert 'const label = String(col?.label ?? "").trim();' in src
    assert "return label || h;" in src, "没填显示名要退回字段名"
    assert "这些列还没填显示名" in src, "缺显示名要点名，不能悄悄用字段名"


def test_preview_survives_edits_with_stale_hint() -> None:
    src = _read(LEDGERS)
    assert "stale={testedDraft !== drafts}" in src
    # 不能再用「草稿变了就整个消失」的写法
    assert "dryResult={testedDraft === drafts ? dryResult : null}" not in src
    assert "配置已改，点上面的按钮重新取一次" in src


def test_preview_css_is_defined() -> None:
    css = _read(CSS)
    for sel in (".sheet-preview {", ".sheet-preview-head {", ".sheet-preview-table {",
                ".sheet-preview-table th,", ".sheet-preview-empty,"):
        assert sel in css, f"缺少样式 {sel}"
    block = css[css.find(".sheet-preview {"):]
    block = block[:block.find("}")]
    assert "border: 1px solid var(--hairline)" in block
    assert "border-radius: var(--radius-sm)" in block
