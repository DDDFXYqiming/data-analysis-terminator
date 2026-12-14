from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "src" / "terminator" / "api" / "profile_plan.py"
IMPORTER = ROOT / "src" / "terminator" / "data" / "importer.py"
DJ_DATA = ROOT / "profiles" / "mock_library" / "data.yaml"


def _read(p: Path) -> str:
    if not p.exists():
        pytest.skip(f"{p.name} 不在这个检出里")
    return p.read_text(encoding="utf-8")


# ------------------------------------------------------------- 引用而非复制


def test_plan_imports_field_types():
    """白名单必须来自 `fields_io`，不能自己又写一份。"""
    src = _read(PLAN)
    assert "from terminator.api.fields_io import FIELD_TYPES" in src
    assert "_FIELD_TYPES = frozenset(FIELD_TYPES)" in src


def test_plan_does_not_redeclare_the_set():
    src = _read(PLAN)
    for line in src.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or stripped.startswith('"'):
            continue
        assert 'frozenset({"datetime", "string", "number", "empty"})' not in stripped


def test_empty_is_still_accepted():
    """`empty` 保持接受（向后兼容）。

    `importer._FIELD_TYPE_MAP` 认它并映射成 keyword，原白名单也允许过。
    收窄一个已在用的值会打破既有配置。
    """
    src = _read(PLAN)
    idx = src.index("_FIELD_TYPES = frozenset(FIELD_TYPES)")
    line = src[idx: idx + 60]
    assert '"empty"' in line


# ------------------------------------------------------- 真实契约的依据


def test_importer_knows_keyword():
    """`keyword` 是 importer 认的真类型 —— 这是放宽的依据，不是猜的。"""
    src = _read(IMPORTER)
    assert '"keyword": "keyword"' in src


def test_real_profile_uses_keyword():
    """真实档案里确实在用 `keyword`。

    如果哪天 `mock_library` 不用了，这条会红 —— 提醒重新确认契约。
    """
    src = _read(DJ_DATA)
    assert "type: keyword" in src or ": keyword" in src


def test_fields_io_has_the_full_set():
    from terminator.api.fields_io import FIELD_TYPES
    from terminator.api.profile_plan import _FIELD_TYPES
    from terminator.data.field_pool import POOL_FIELD_TYPES
    from terminator.data.importer import _FIELD_TYPE_MAP

    assert {"keyword", "text", "date", "boolean", "string_list"} <= set(FIELD_TYPES)
    assert set(FIELD_TYPES) | {"empty"} == set(POOL_FIELD_TYPES) == _FIELD_TYPES == set(_FIELD_TYPE_MAP)


# ------------------------------------------------------------------ 提示文案


def test_hint_is_grouped_not_a_flat_list():
    src = _read(PLAN)
    idx = src.index("bad_field_type")
    chunk = src[idx: idx + 900]
    assert "与字段页一致" in chunk
    for group in ("文本", "数值", "时间"):
        assert group in chunk, f"提示里缺「{group}」分组"


def test_hint_mentions_keyword():
    """最常被拒的就是 keyword —— 提示里必须出现它。"""
    src = _read(PLAN)
    idx = src.index("bad_field_type")
    chunk = src[idx: idx + 900]
    assert "keyword" in chunk


# ------------------------------------------------------- 真实档案全量回归


def test_every_real_profile_type_is_accepted():
    import yaml

    from terminator.api.profile_plan import _FIELD_TYPES

    seen: dict[str, str] = {}
    for data_yaml in sorted((ROOT / "profiles").glob("*/data.yaml")):
        cfg = yaml.safe_load(data_yaml.read_text(encoding="utf-8")) or {}
        for name, kind in (cfg.get("field_types") or {}).items():
            seen.setdefault(str(kind), data_yaml.parent.name)

    if not seen:
        pytest.skip("profiles/ 下没有 data.yaml")

    rejected = {kind: prof for kind, prof in seen.items() if kind not in _FIELD_TYPES}
    assert not rejected, (
        "这些类型真实档案在用，但建档校验不认 —— 会导致该档案的字段被拒："
        + "、".join(f"{kind}（见于 {prof}）" for kind, prof in sorted(rejected.items()))
    )


def test_keyword_dominates_real_profiles():
    import yaml

    counts: dict[str, int] = {}
    for data_yaml in sorted((ROOT / "profiles").glob("*/data.yaml")):
        cfg = yaml.safe_load(data_yaml.read_text(encoding="utf-8")) or {}
        for kind in (cfg.get("field_types") or {}).values():
            counts[str(kind)] = counts.get(str(kind), 0) + 1

    if not counts:
        pytest.skip("profiles/ 下没有 data.yaml")

    assert counts.get("keyword", 0) >= 5, f"keyword 只有 {counts.get('keyword', 0)} 次，与 issue 的前提不符"
