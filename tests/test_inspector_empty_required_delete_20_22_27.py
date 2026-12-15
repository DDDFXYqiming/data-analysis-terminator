"""属性面板三条体验（#20 / #22 / #27）。

## #20 —— 没选中块时只说「还没选中内容块」

原来右栏「属性」页在没有选中块时只有一句提示，用户不知道下一步该点哪。
现在带 `sectionBlocks`：空态直接列出本节可点的块（「1 标题 · 表格 · 指标」），
点一下就等于在画布上点了那个块（`selectBlock(activeSec.section.id, index)`）。

## #22 —— 没有必填标记，指标可以空着、块就显示空

- 「指标」字段标签加 `*`（`<span className="ins-required">`），只对需要指标的块类型生效
  （text / catalog 本来就不需要指标）
- 指标空着时，属性栏直接说「还没选指标，这个块现在是空的。」
- 画布上的块（BlockRenderer）在指标为空时不再默默空着 —— 显示「这个块还没有绑定指标」+ 指引

## #27 —— 面板顶部的红色「删除内容块」紧挨着关闭 ×

删除按钮从右栏头部（`actions`）挪到 footer，放在「试跑当前指标」下面，
离关闭 × 远了，也带 `ins-delete-btn` 样式（宽度撑满、居中）。
"""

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


# ---------------- #20 ----------------


def test_empty_inspector_lists_section_blocks() -> None:
    """空态不是只有一句话，而是把本节可点的块列出来。"""
    src = _read(INSPECTOR)
    assert "sectionBlocks" in src
    assert "ins-no-block-list" in src
    assert "onSelectBlock(i)" in src
    # 点列表项走的是 block 的索引
    assert "onClick={() => onSelectBlock(i)}" in src


def test_empty_state_still_explains_without_blocks() -> None:
    """本节一个块都没有时退回原句，别把空态留成空白。"""
    src = _read(INSPECTOR)
    assert "在画布上点一个块，这里会显示它的属性。" in src


def test_app_wires_section_blocks_into_the_inspector() -> None:
    """App 得把「本节块清单」和「选中回调」传进去，否则列表出不来。"""
    app = _read(APP)
    assert "sectionBlocks=" in app
    assert "onSelectBlock=" in app
    assert "selectBlock(activeSec.section.id, index)" in app
    assert "blocksOf(activeSec.section)" in app


def test_list_item_labels_are_human_readable() -> None:
    """列表项文案用中文块类型，不是 type 的英文原文。"""
    app = _read(APP)
    assert 'blockNames[b.type] || "内容块"' in app


# ---------------- #22 ----------------


def test_metric_field_has_required_marker() -> None:
    src = _read(INSPECTOR)
    assert 'required={block.type !== "text" && block.type !== "catalog"}' in src
    assert 'className="ins-required"' in src
    # 语义上给读屏留个标题
    assert 'title="必填"' in src


def test_empty_metric_warns_end_user_in_inspector() -> None:
    src = _read(INSPECTOR)
    assert "还没选指标，这个块现在是空的。" in src
    assert 'className="ins-required-hint"' in src


def test_empty_metric_block_shows_message_on_canvas() -> None:
    """块上也不能沉默地空着 —— BlockRenderer 直接给出提示。"""
    src = _read(RENDERER)
    assert "METRIC_OPTIONAL_TYPES" in src
    assert "这个块还没有绑定指标。" in src
    assert "block-empty-metric" in src
    # text / catalog 不算缺指标，不能被拦
    assert '"text", "catalog"' in src


# ---------------- #27 ----------------


def test_delete_button_is_no_longer_in_the_header() -> None:
    """旧的头部 action 里不能再有删除按钮。"""
    src = _read(INSPECTOR)
    assert "actions={" not in src
    # 旧文案「删除」不再以 action 出现
    assert "          删除\n" not in src


def test_delete_button_lives_in_the_footer() -> None:
    src = _read(INSPECTOR)
    footer = src.split("footer={", 1)[1]
    assert "删除这个块" in footer
    assert 'aria-label="删除内容块"' in footer
    assert 'className="ins-delete-btn"' in footer
    # footer 里仍然保留「试跑当前指标」按钮
    assert "试跑当前指标" in footer


def test_new_styles_exist() -> None:
    css = _read(CSS)
    for name in (".ins-no-block-list", ".ins-no-block-item", ".ins-required", ".block-empty-metric", ".ins-delete-btn"):
        assert name in css, f"缺样式 {name}"
