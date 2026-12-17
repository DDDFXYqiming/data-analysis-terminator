"""#181 内容块属性标题用中文类型+当前标题；#182 编辑器三处菜单图标统一。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSPECTOR = ROOT / "web" / "src" / "components" / "Inspector.tsx"
APP = ROOT / "web" / "src" / "App.tsx"
OUTLINE = ROOT / "web" / "src" / "components" / "Outline.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


# ---------- #181 ----------

def test_inspector_header_uses_chinese_kind_and_title() -> None:
    src = _read(INSPECTOR)
    assert "blockTypeName" in src and "blockIndex" in src
    assert 'className="ins-block-kind"' in src
    assert 'className="ins-block-title"' in src
    assert 'className="ins-block-ord"' in src
    assert "第 {blockIndex ?? 1} 块" in src


def test_tech_type_moves_to_detail() -> None:
    src = _read(INSPECTOR)
    # 顶部不再直接放 block.type 标签
    header = src[src.index('className="ins-block-info"'): src.index('className="ins-block-info"') + 800]
    assert 'className="ins-type"' not in header
    assert "技术类型" in src and "block.type" in src
    assert "ins-tech" in src


def test_app_passes_block_index_and_type_name() -> None:
    app = _read(APP)
    assert "blockIndex={selected ? selected.idx + 1 : 1}" in app
    assert 'blockTypeName={blockNames[currentBlock?.type ?? ""] || "内容块"}' in app


def test_block_header_css_exists() -> None:
    css = _read(CSS)
    for cls in (".ins-block-kind", ".ins-block-title", ".ins-block-ord", ".ins-tech"):
        assert cls in css, cls


# ---------- #182 ----------

def test_outline_chapter_section_menu_icons() -> None:
    src = _read(OUTLINE)
    for icon in ("EditOutlined", "ArrowUpOutlined", "ArrowDownOutlined", "DeleteOutlined"):
        assert icon in src
    assert 'label: "重命名", icon: <EditOutlined />' in src
    assert 'label: "上移", icon: <ArrowUpOutlined />' in src
    assert 'label: "下移", icon: <ArrowDownOutlined />' in src
    assert 'label: "删除" + kind, icon: <DeleteOutlined />' in src


def test_block_toolbar_retains_named_action_icons() -> None:
    app = _read(APP)
    block_tools = app.split('className="block-tools"', 1)[1].split("</span>", 1)[0]
    actions, dropdown = block_tools.split("<Dropdown", 1)
    for name, icon in (("上移", "ArrowUpOutlined"), ("下移", "ArrowDownOutlined"),
                       ("复制", "CopyOutlined"), ("删除内容块", "DeleteOutlined")):
        assert f'icon={{<{icon} />}} title="{name}" aria-label="{name}"' in actions
        assert f'label: "{name}"' not in dropdown
    assert 'danger icon={<DeleteOutlined />}' in actions
    assert 'label: "取真实数据", icon: <ReloadOutlined />' in dropdown


def test_menu_icons_are_neutral_and_danger_keeps_red() -> None:
    css = _read(CSS)
    i = css.find(".ant-dropdown-menu .ant-dropdown-menu-item .anticon")
    assert i >= 0
    block = css[i: i + 200]
    assert "var(--ink-tertiary" in block
    assert ".ant-dropdown-menu-item-danger" in css
