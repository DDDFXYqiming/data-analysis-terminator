from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODAL = ROOT / "web" / "src" / "components" / "ImportDataModal.tsx"
CSS = ROOT / "web" / "src" / "components" / "ImportDataModal.css"
LOGIC = ROOT / "web" / "src" / "importMapping.ts"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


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


def test_import_method_is_a_radio_group() -> None:
    src = _read(MODAL)
    assert 'role="radiogroup" aria-label="导入方式"' in src
    assert "合并更新（默认）" in src
    assert "重建索引，整份替换现有数据" in src
    assert 'type="radio"' in src
    assert 'type="checkbox"' not in src.split("import-method")[0].split("<Upload.Dragger")[0]


def test_recreate_risk_only_when_selected() -> None:
    src = _read(MODAL)
    risk = re.search(r'\{recreate\s*&&\s*!local\s*&&\s*\(\s*(<div className="import-replace-risk".*?)\n\s*\)\}', src, re.S)
    assert risk
    chunk = risk.group(1)
    assert "整份替换会删掉目标索引里的全部旧记录" in chunk
    assert "影响范围" in chunk
    assert "不能撤销" in chunk
    assert "先导出一次备份" in chunk
    assert "import-backup-row" in chunk
    assert "exportBackup()" in chunk
    assert "新版本只包含本次导入的记录，历史版本仍保留。" in src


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
        assert cls in css, f"{cls} 必须在台账组件里有样式"
