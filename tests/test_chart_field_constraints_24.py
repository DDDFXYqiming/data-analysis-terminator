from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSPECTOR = ROOT / "web" / "src" / "components" / "Inspector.tsx"


def _read(p: Path) -> str:
    assert p.exists(), f"缺少 {p.name}"
    return p.read_text(encoding="utf-8")


def test_label_select_disables_numeric_options() -> None:
    src = _read(INSPECTOR)
    at = src.find('<Field label="标签字段">')
    assert at >= 0
    block = src[at:at + 1000]
    assert "disabled: f.numeric" in block, "数值列在标签字段里必须禁用"
    assert "不能当标签" in block, "禁用项的文案要说清为什么不能选"


def test_label_placeholder_is_human() -> None:
    src = _read(INSPECTOR)
    assert 'placeholder="请选择文字字段"' in src
    assert "请选择有效标签字段" not in src


def test_field_mapping_has_a_plain_language_hint() -> None:
    src = _read(INSPECTOR)
    assert "标签字段选文字字段，数值字段选数字字段" in src
    at = src.find("标签字段选文字字段")
    assert src.find('<Field label="标签字段">', at) > at > 0
    assert src.find('hint="这里选择指标结果中的字段，不是原始数据列。"') < at


def test_value_select_mentions_multiple() -> None:
    src = _read(INSPECTOR)
    i = src.find('<Field label="数值字段">')
    block = src[i:i + 800]
    assert "选数值字段（可多选）" in block
