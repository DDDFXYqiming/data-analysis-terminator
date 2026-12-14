"""五个层级词有了解释（#519）。

## issue 说的「没有任何解释」其实半对半错

- 「模块」：**有**解释。`blockChoices.ts` 的 `descriptions[module]` 给每个模块
  一句中文（「按分类统计分布」），选块器里也显示了。
- 五个词**之间的关系**：**没有**任何地方解释。

小白用户看到「新建指标」和「添加块」会以为是一回事，实际上：

    模块（统计方法的模板）→ 指标（接到你数据上的一份配置）→ 块（报告里的一段）
                                                          → 小节 → 章节

所以这轮补的是**关系**，不是给每个词再加一句同义反复。

## 为什么做成「点开才看」

常驻引导只在第一次有用，之后纯粹占地方。图标放在「报告结构」标题旁边，
点开才显示，不主动弹、不打断流程。

## 文案口径必须和 README 一致

README 说「一份报告档案保存字段、统计指标和版式」「多个章节和台账可以共用
同一项指标」。说明文案沿用同一套说法，避免界面和文档各说一套。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEGEND = ROOT / "web" / "src" / "components" / "StructureLegend.tsx"
OUTLINE = ROOT / "web" / "src" / "components" / "Outline.tsx"
CSS = ROOT / "web" / "src" / "index.css"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_legend_covers_all_five_levels():
    src = _read(LEGEND)
    for term in ("模块", "指标", "块", "小节", "章节"):
        assert f'term: "{term}"' in src, f"没解释「{term}」"


def test_legend_explains_the_chain_not_just_synonyms():
    """要有「模块→指标→块」这条链，不能只是五个同义解释。"""
    src = _read(LEGEND)
    assert "模块 → 指标 → 块 → 小节 → 章节" in src


def test_legend_says_modules_are_templates():
    src = _read(LEGEND)
    assert "模板" in src
    assert "还没有接你的数据" in src


def test_legend_says_metrics_are_shared():
    """README 的「多个章节和台账可以共用同一项指标」必须体现。"""
    src = _read(LEGEND)
    assert "共用" in src


def test_legend_is_mounted_in_the_outline_header():
    src = _read(OUTLINE)
    assert 'import { StructureLegend } from "./StructureLegend"' in src
    assert "<StructureLegend />" in src
    # 必须挂在 outline-head 里（「报告结构」标题那一行），不是随便哪个角落
    head = src.split('className="outline-head"', 1)[1]
    assert "<StructureLegend />" in head.split("</div>", 1)[0]


def test_legend_is_click_triggered_not_hover():
    """内容比一行提示长，悬停路过会误弹，键盘用户也没法悬停。"""
    src = _read(LEGEND)
    assert 'trigger={["click"]}' in src
    assert 'trigger={["hover"]}' not in src


def test_legend_trigger_is_keyboard_reachable():
    src = _read(LEGEND)
    assert "tabIndex={0}" in src
    assert 'aria-label="报告结构说明"' in src


def test_legend_styles_only_use_variables_that_exist():
    """写 CSS 变量前先确认它在用 —— 上一轮差点用了不存在的 --line-soft。"""
    css = _read(CSS)
    legend_css = css.split(".structure-legend-trigger", 1)[1].split(".ins-no-block", 1)[0]
    used = set()
    for chunk in legend_css.split("var(")[1:]:
        name = chunk.split(")", 1)[0]
        if name.startswith("--"):
            used.add(name)
    assert used, "这段 CSS 居然一个变量都没用"
    for name in used:
        # 判定标准：这个变量在别的样式里也被用过（说明它是真的存在的主题变量）
        assert css.count(f"var({name})") >= 2, f"{name} 只在这里出现，可能不存在"
