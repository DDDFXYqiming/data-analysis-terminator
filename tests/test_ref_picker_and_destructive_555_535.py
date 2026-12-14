"""引用下拉分组（#555）与删除类提案危险分级（#535）的合同。

## #555

引用入口把整篇报告的块平铺成一个长列表，用户只能上下滚动碰运气。
改法：按小节分组、当前小节置顶、「跟随选区/不引用」固定在最上面，
搜索仍跨组过滤。取值查找仍用平铺表，渲染用分组表。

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


# ------------------------------------------------------------ #555 分组


def test_ref_groups_put_current_section_first():
    src = _read(APP)
    assert "refGroups" in src
    assert "当前小节" in src
    # 当前小节组排在其他小节组之前
    assert src.index("当前小节") < src.index("sectionGroups")


def test_ref_groups_group_by_section():
    src = _read(APP)
    assert "label: `小节 · ${section.title}`" in src
    assert "整节引用" in src
    # 其他小节按 section id 归组
    assert 'r.sec.section.id === section.id' in src


def test_ref_flat_list_still_used_for_lookup():
    """取值查找保持平铺（matches/refTarget 的判据不能被分组结构弄坏）。"""
    src = _read(APP)
    assert re.search(r"const matches = refOptions\.filter", src)
    assert "options={refGroups}" in src


def test_ref_empty_current_section_has_placeholder():
    """当前小节没有块时不能渲染空组头。"""
    src = _read(APP)
    assert "本节暂无内容块" in src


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
