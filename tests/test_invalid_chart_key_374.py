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


def test_renderer_reads_snake_case_only():
    src = _src(RENDERER)
    assert "cfg.chart_type" in src
    assert "cfg.chartType" not in src


def test_inspector_reads_snake_case_only():
    src = _src(INSPECTOR)
    assert "cfg.chart_type" in src
    assert "cfg.chartType" not in src
