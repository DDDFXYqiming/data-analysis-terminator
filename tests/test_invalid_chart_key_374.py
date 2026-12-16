from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RENDERER = ROOT / "web" / "src" / "components" / "BlockRenderer.tsx"
INSPECTOR = ROOT / "web" / "src" / "components" / "Inspector.tsx"


def _src(p: Path) -> str:
    if not p.exists():
        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


# ------------------------------------------------------------ 前端确实是蛇形


def test_renderer_reads_snake_case_only():
    """渲染器只读 `chart_type` —— 这是「驼峰键写进去没用」的依据。"""
    src = _src(RENDERER)
    assert "cfg.chart_type" in src
    assert "cfg.chartType" not in src


def test_inspector_reads_snake_case_only():
    """属性栏同 —— 两处都读蛇形，驼峰键无处生效。"""
    src = _src(INSPECTOR)
    assert "cfg.chart_type" in src
    assert "cfg.chartType" not in src
