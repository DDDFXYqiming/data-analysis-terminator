from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGERS = ROOT / "web" / "src" / "components" / "Ledgers.tsx"
CSS = ROOT / "web" / "src" / "components" / "Ledgers.css"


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
