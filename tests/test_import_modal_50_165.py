"""导入弹窗两处 UX 修正（issue #50 / #165）。

#50 表头映射是一张 N 行、每行一个下拉的大表，没有推荐值说明。
现在：有推荐值（同名 / 别名 / 写法不同）的行默认折叠成「已按推荐选好 N 列」，
     只把要人确认的行（未对应 / 冲突 / 手动改过）摆到前面；自动行挂「推荐」标。
     分组逻辑抽到 `web/src/importMapping.ts` 的 `splitMappingRows`，node 行为测试见
     `web/test/import-mapping.test.mjs`。

#165 导入方式与风险说明挤在一起。
现在：上传区下面独立「导入方式」单选组 —— 默认「合并更新（默认）」，另一项
     「重建索引，整份替换现有数据」；只有选中替换才展开红色风险块（影响范围 /
     不可撤销 / 再次确认 / 备份入口），退回合并即收起。标题用档案显示名 + 目标索引。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODAL = ROOT / "web" / "src" / "components" / "ImportDataModal.tsx"
CSS = ROOT / "web" / "src" / "index.css"
LOGIC = ROOT / "web" / "src" / "importMapping.ts"
NODE_TEST = ROOT / "web" / "test" / "import-mapping.test.mjs"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- #50 表头映射


def test_mapping_uses_split_helper() -> None:
    src = _read(MODAL)
    assert 'from "../importMapping"' in src
    assert "splitMappingRows(mapping?.rows, overrides)" in src


def test_confirm_group_lists_needs_confirm_rows() -> None:
    src = _read(MODAL)
    assert "需要确认" in src
    assert "needsConfirm.length" in src
    assert "已按推荐选好 {autoMatched.length} 列，点开核对或修改" in src
    assert "<details className=\"import-map-auto\">" in src


def test_auto_rows_carry_a_recommend_badge() -> None:
    src = _read(MODAL)
    assert "import-map-badge recommend" in src
    assert ">推荐</span>" in src


def test_split_logic_defines_groups() -> None:
    src = _read(LOGIC)
    assert "export function splitMappingRows" in src
    assert "export function duplicateTargets" in src
    assert "needsConfirm" in src and "autoMatched" in src


def test_node_test_registered() -> None:
    reg = ROOT / "tests" / "test_node_regressions.py"
    assert '"web/test/import-mapping.test.mjs"' in _read(reg)
    assert NODE_TEST.exists()


# ---------------------------------------------------------------- #165 导入方式分组


def test_import_method_is_a_radio_group() -> None:
    src = _read(MODAL)
    assert 'role="radiogroup" aria-label="导入方式"' in src
    assert "合并更新（默认）" in src
    assert "重建索引，整份替换现有数据" in src
    assert 'type="radio"' in src
    assert 'type="checkbox"' not in src.split("import-method")[0].split("<Upload.Dragger")[0]


def test_recreate_risk_only_when_selected() -> None:
    src = _read(MODAL)
    assert "{recreate && (" in src
    chunk = src[src.index("import-replace-risk"):]
    assert "整份替换会删掉目标索引里的全部旧记录" in chunk
    assert "影响范围" in chunk
    assert "不能撤销" in chunk
    assert "先导出一次备份" in chunk
    # 备份链接在 recreate 条件里（原来在 recreate label 下，总是显示）
    at = src.index("{recreate && (")
    assert src.index("import-backup-row") > at


def test_modal_title_has_display_name_and_index() -> None:
    src = _read(MODAL)
    assert "import-modal-title" in src
    assert "import-modal-index" in src
    assert "目标索引" in src
    assert "targetInfo.title || profile" in src
    assert "targetInfo.index" in src


def test_css_defines_new_classes() -> None:
    css = _read(CSS)
    for cls in (
        ".import-modal-title", ".import-modal-index", ".import-upload",
        ".import-method", ".import-method-option", ".import-replace-risk",
        ".import-map-group", ".import-map-auto", ".import-map-badge.recommend",
    ):
        assert cls in css, f"{cls} 必须在 index.css 里有样式"
