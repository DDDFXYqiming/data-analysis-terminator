"""引用下拉分组（#555）与删除类提案危险分级（#535）的合同。

## #555

引用入口把整篇报告的块平铺成一个长列表，用户只能上下滚动碰运气。
现在由独立选择器按对象类型筛选；章节、名称和标识仍须可搜索，引用通过唯一值解析。


## #535

删章删节和改标题共用一个「接受」，手抖点错会丢一整章。
改法：接受前对删除类提案弹危险确认并列出影响面；非删除类照旧一键接受。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "web" / "src" / "App.tsx"
STRUCT = ROOT / "web" / "src" / "useEditorStructure.tsx"


def _read(p: Path) -> str:
    if not p.exists():
        import pytest

        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


PICKER = APP.parent / "chat" / "ReferencePicker.tsx"


def test_reference_modes_and_keyboard_selection():
    src = _read(PICKER)
    for mode in ("auto", "object", "none"):
        assert f'value: "{mode}"' in src
    assert 'role="listbox"' in src and 'role="option" aria-selected={i === selected}' in src
    assert "ArrowDown:" in src and "ArrowUp:" in src
    assert 'e.key === "Enter"' in src and "onApply(item.value)" in src


def test_ref_objects_keep_chapter_and_section_searchable():
    src = _read(APP).split("const scopeItems =", 1)[1].split("const refOptions =", 1)[0]
    for kind in ("section", "block", "metric", "module"):
        assert f'kind: "{kind}"' in src
    assert "item.sec === activeSec" in src
    assert "detail: [sec.chapter, sec.section.title," in src
    picker = _read(PICKER)
    assert "item.kind === kind" in picker
    assert "[item.name, item.detail, item.value, item.label].some(" in picker


def test_ref_flat_list_rejects_missing_or_ambiguous_values():
    src = _read(APP)
    assert "options={scopeItems}" in src
    assert "planOption, ...scopeItems" in src
    assert "refOptions.filter(item => item.value === value)" in src
    assert "matches.length === 1 ? matches[0] : undefined" in src
    assert "invalidReference={!resolveReference(reference)}" in src


def test_empty_or_filtered_out_ref_cannot_be_applied():
    src = _read(PICKER)
    assert "!rows.length" in src and "暂无可引用对象" in src and "没有匹配的" in src
    assert 'mode === "object" ? rows[selected]?.value : mode' in src
    assert "disabled={!target}" in src


# --------------------------------------------------- #535 危险分级确认


def test_confirm_destructive_gates_both_accepts():
    src = _read(STRUCT)
    assert "confirmDestructive" in src
    m = re.search(r"acceptChange: \(id: string\) =>\s*confirmDestructive", src)
    assert m, "acceptChange 必须经过删除确认闸"
    m = re.search(r"acceptTurn: \(turnNo: number\) =>\s*confirmDestructive", src)
    assert m, "acceptTurn 必须经过删除确认闸"


def test_confirm_destructive_covers_all_del_kinds():
    src = _read(STRUCT)
    assert 'it.kind === "deleteChapter"' in src
    assert 'it.kind === "deleteSection"' in src
    assert 'it.kind === "removeBlock"' in src


def test_confirm_destructive_lists_impact_and_has_danger_button():
    src = _read(STRUCT)
    assert "it.summary" in src, "确认框要列出每一项删除的摘要（影响面）"
    assert 'okButtonProps: { danger: true }' in src
    assert "撤销本轮" in src, "要告诉用户删除后还能整体退回"


def test_non_destructive_passes_through():
    """没有删除项时必须直接放行 —— 不能给改标题也弹确认。"""
    src = _read(STRUCT)
    m = re.search(r"if \(!dels\.length\) \{\s*onOk\(\);\s*return;\s*\}", src)
    assert m
