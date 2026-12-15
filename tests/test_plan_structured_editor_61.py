"""待审方案的结构化编辑器（issue #61）。

现象：待审方案里「模块」是自由文本输入框要手打英文名，章节/小节直接给 JSON 文本框编辑。
期望：换成结构化编辑器，JSON 只作只读详情。

改法：
- 模块从 Select 里选（中文别名在前，英文名在括号里；候选取 /api/modules）；
- 「报告结构」改成结构化编辑器：章标题 Input、小节标题 Input、渲染器 Select、
  用到指标 Select（多选）；JSON 降级为 <details> 里的只读 <pre>（.plan-json-view）；
- 渲染器候选来自后端 known_renderers（plan-check 的 renderers 字段），前端不另抄白名单。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "web" / "src" / "components" / "ProfilePlanReview.tsx"
APP = ROOT / "web" / "src" / "App.tsx"
CSS = ROOT / "web" / "src" / "index.css"
PLAN_PY = ROOT / "src" / "terminator" / "api" / "profile_plan.py"
RT_PY = ROOT / "src" / "terminator" / "api" / "response_types.py"
OPENAPI = ROOT / "web" / "openapi.json"
GEN = ROOT / "web" / "src" / "api-types.gen.ts"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_module_is_a_select_with_chinese_alias() -> None:
    src = _read(REVIEW)
    assert 'aria-label="指标模块"' in src
    assert "moduleOptions" in src
    assert "aliasOf" in src
    assert "showSearch" in src
    # 不再是「手打英文名」的裸 Input
    assert 'aria-label="指标模块" style={{ width: 220 }}' not in src
    assert "选择模块" in src


def test_chapters_and_sections_are_structured_editors() -> None:
    src = _read(REVIEW)
    assert 'aria-label={`第 ${ci + 1} 章标题`}' in src
    assert 'aria-label={`小节 ${section.id} 标题`}' in src
    assert 'aria-label={`小节 ${section.id} 渲染器`}' in src
    assert 'aria-label={`小节 ${section.id} 用到的指标`}' in src
    assert "renameChapter(" in src and "updateSection(" in src
    # JSON 只作只读详情，不再是可编辑 textarea
    assert '<pre className="plan-json-view"' in src
    assert 'jsonEditor("chapters"' not in src
    assert 'jsonEditor("sections"' not in src


def test_app_passes_modules_into_plan_review() -> None:
    app = _read(APP)
    assert "modules={modules}" in app
    assert "<ProfilePlanReview" in app


def test_backend_returns_renderers_whitelist() -> None:
    plan = _read(PLAN_PY)
    assert '"renderers": sorted(known_renderers())' in plan
    rt = _read(RT_PY)
    assert "renderers: list[str]" in rt


def test_published_schema_matches_renderers_field() -> None:
    spec = json.loads(_read(OPENAPI))
    schema = spec["components"]["schemas"]["ProfilePlanCheck"]
    assert "renderers" in schema["properties"]
    assert schema["properties"]["renderers"]["type"] == "array"
    assert "renderers" in schema["required"]
    gen = _read(GEN)
    start = gen.index("ProfilePlanCheck: {")
    block = gen[start : gen.index("/** ProfileRenamed */", start)]
    assert "renderers: string[];" in block


def test_structured_editor_css_defined() -> None:
    css = _read(CSS)
    for cls in (".plan-structure", ".plan-chapter", ".plan-section-row", ".plan-json-view"):
        assert cls in css, f"缺 {cls} 样式"
