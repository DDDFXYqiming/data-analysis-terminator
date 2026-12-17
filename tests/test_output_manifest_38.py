from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "web" / "src" / "components" / "OutputSettings.tsx"
OUTPUT_CSS = ROOT / "web" / "src" / "components" / "OutputSettings.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_manifest_lists_every_format() -> None:
    src = _read(OUTPUT)
    assert "保存后会产出这些文件" in src
    assert "{kinds.map((k) => {" in src, "三种格式都要列出来，不能只看当前 tab"
    assert 'className="output-manifest-format"' in src


def test_manifest_marks_empty_format_explicitly() -> None:
    src = _read(OUTPUT)
    assert 'list.length === 0 ?' in src
    assert "不产出" in src, "没配文件的格式必须明说，不能空着"
    assert 'className={list.length ? "" : "is-empty"}' in src


def test_manifest_shows_filename_and_chapter() -> None:
    src = _read(OUTPUT)
    assert "<code>{f.filename}</code>" in src
    assert "const chapter = f.chapter" in src
    assert ': "全文"' in src, "没选章的按「全文」显示"


def test_manifest_css_defined() -> None:
    css = _read(OUTPUT_CSS)
    for sel in (".output-manifest {", ".output-manifest-head {", ".output-manifest-format",
                ".output-manifest-file", ".output-manifest-none", ".output-manifest li.is-empty"):
        assert sel in css, f"缺少样式 {sel}"
    assert "var(--hairline)" in css[css.find(".output-manifest {"):][:200]
