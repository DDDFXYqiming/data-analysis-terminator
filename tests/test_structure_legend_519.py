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
    src = _read(LEGEND)
    assert "模块 → 指标 → 块 → 小节 → 章节" in src


def test_legend_says_modules_are_templates():
    src = _read(LEGEND)
    assert "模板" in src
    assert "还没有接你的数据" in src


def test_legend_says_metrics_are_shared():
    src = _read(LEGEND)
    assert "共用" in src


def test_legend_is_mounted_in_the_outline_header():
    src = _read(OUTLINE)
    assert 'import { StructureLegend } from "./StructureLegend"' in src
    assert "<StructureLegend />" in src
    head = src.split('className="outline-head"', 1)[1]
    assert "<StructureLegend />" in head.split("</div>", 1)[0]


def test_legend_is_click_triggered_not_hover():
    src = _read(LEGEND)
    assert 'trigger={["click"]}' in src
    assert 'trigger={["hover"]}' not in src


def test_legend_trigger_is_keyboard_reachable():
    src = _read(LEGEND)
    assert "tabIndex={0}" in src
    assert 'aria-label="报告结构说明"' in src


def test_legend_styles_only_use_variables_that_exist():
    css = _read(CSS)
    legend_css = css.split(".structure-legend-trigger", 1)[1].split(".ins-no-block", 1)[0]
    used = set()
    for chunk in legend_css.split("var(")[1:]:
        name = chunk.split(")", 1)[0]
        if name.startswith("--"):
            used.add(name)
    assert used, "这段 CSS 居然一个变量都没用"
    for name in used:
        assert css.count(f"var({name})") >= 2, f"{name} 只在这里出现，可能不存在"
