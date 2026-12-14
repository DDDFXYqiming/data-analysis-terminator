from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tools" / "pi-sidecar" / "server.mjs"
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


# ---------------------------------------------------------------- 工具侧校验


def test_camel_case_keys_are_rejected():
    src = _src(SERVER)
    assert "snakeOf" in src
    for camel in ("chartType", "chartOptions", "emptyText"):
        assert f"{camel}:" in src, f"{camel} 没有映射到蛇形键"


def test_reject_names_the_correct_key():
    """拒绝必须给出正确键名 —— 只说「键无效」等于让模型去猜。"""
    src = _src(SERVER)
    idx = src.index("这些配置键不会生效")
    chunk = src[max(0, idx - 200): idx + 600]
    assert "snakeOf[k]" in chunk, "没有把正确键名带出来"


def test_reject_says_why_it_matters():
    """要说清「不报错但界面不变」，否则用户以为只是命名规范问题。"""
    src = _src(SERVER)
    idx = src.index("这些配置键不会生效")
    chunk = src[idx: idx + 700]
    assert "读不到" in chunk or "不变" in chunk


def test_invalid_chart_type_value_is_rejected():
    src = _src(SERVER)
    assert "CHART_TYPE_VALUES" in src
    assert "不能识别" in src
    # 四个合法值要和前端一致
    for v in ("line", "bar", "pie", "area"):
        assert f'"{v}"' in src


def test_chart_type_values_match_frontend():
    """工具侧的有效取值必须和属性栏的选项一致 —— 两处各写一份会分叉。"""
    server = _src(SERVER)
    inspector = _src(INSPECTOR)
    idx = server.index("CHART_TYPE_VALUES")
    line = server[idx: idx + 120]
    for v in ("line", "bar", "pie", "area"):
        assert f'"{v}"' in line, f"工具侧缺 {v}"
        assert f'value: "{v}"' in inspector, f"前端缺 {v}"


def test_rejection_uses_unified_marker():
    src = _src(SERVER)
    idx = src.index("这些配置键不会生效")
    chunk = src[max(0, idx - 400): idx]
    assert "return rejected(" in chunk


# --------------------------------------------------------------- 不许误伤


def test_unknown_non_camel_keys_are_not_rejected():
    """不认识的键 ≠ 错的键。

    凭印象列白名单会把合法键拒掉（各块类型用的键不同）。
    这条钉住：只做了驼峰分身这一条规则。
    """
    src = _src(SERVER)
    idx = src.index("const badKeys")
    chunk = src[idx: idx + 300]
    assert "k in snakeOf" in chunk
    assert "in snakeOf" in chunk
    # 不该出现「不在允许列表里就拒绝」这种写法
    assert "allowed" not in chunk.lower()
    assert "whitelist" not in chunk.lower()
