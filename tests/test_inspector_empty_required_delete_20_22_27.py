from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSPECTOR = ROOT / "web" / "src" / "components" / "Inspector.tsx"
RENDERER = ROOT / "web" / "src" / "components" / "BlockRenderer.tsx"
APP = ROOT / "web" / "src" / "App.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_empty_inspector_lists_section_blocks() -> None:
    src = _read(INSPECTOR)
    assert "sectionBlocks" in src
    assert "ins-no-block-list" in src
    assert "onSelectBlock(i)" in src
    assert "onClick={() => onSelectBlock(i)}" in src


def test_empty_state_still_explains_without_blocks() -> None:
    src = _read(INSPECTOR)
    assert "在画布上点一个块，这里会显示它的属性。" in src


def test_app_wires_section_blocks_into_the_inspector() -> None:
    app = _read(APP)
    assert "sectionBlocks=" in app
    assert "onSelectBlock=" in app
    assert "selectBlock(activeSec.section.id, index)" in app
    assert "blocksOf(activeSec.section)" in app


def test_list_item_labels_are_human_readable() -> None:
    app = _read(APP)
    assert 'blockNames[b.type] || "内容块"' in app


def test_metric_field_has_required_marker() -> None:
    src = _read(INSPECTOR)
    assert 'required={needsMetric}' in src
    assert 'const needsMetric = !["text", "scope", "catalog"].includes(block.type)' in src
    assert 'className="ins-required"' in src
    assert 'title="必填"' in src


def test_empty_metric_warns_end_user_in_inspector() -> None:
    src = _read(INSPECTOR)
    assert "还没选指标，这个块现在是空的。" in src
    assert 'className="ins-required-hint"' in src


def test_empty_metric_block_shows_message_on_canvas() -> None:
    src = _read(RENDERER)
    assert "METRIC_REQUIRED_TYPES.has(block.type)" in src
    assert "这个块还没有绑定指标。" in src
    assert "block-empty-metric" in src
    required = src.split("const METRIC_REQUIRED_TYPES", 1)[1].split("]);", 1)[0]
    assert all(kind not in required for kind in ('"text"', '"scope"', '"catalog"'))
    assert '"table"' in required and '"matrix"' in required


def test_delete_button_is_no_longer_in_the_header() -> None:
    src = _read(INSPECTOR)
    assert "actions={" not in src
    assert "          删除\n" not in src


def test_delete_button_lives_in_the_footer() -> None:
    src = _read(INSPECTOR)
    footer = src.split("footer={", 1)[1]
    assert "删除这个块" in footer
    assert 'aria-label="删除内容块"' in footer
    assert 'className="ins-delete-btn"' in footer
    assert "试跑当前指标" in footer


def test_new_styles_exist() -> None:
    css = _read(CSS)
    for name in (".ins-no-block-list", ".ins-no-block-item", ".ins-required", ".block-empty-metric", ".ins-delete-btn"):
        assert name in css, f"缺样式 {name}"
