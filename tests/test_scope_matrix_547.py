from types import SimpleNamespace

from terminator.render.table_section import (
    TABLE_BLOCK_TYPES, _matrix, render_table_section, scope_preview_values,
)
from terminator.render.table_rows import split_table_row


def test_scope_word_and_canvas_share_render_values_and_missing_is_not_zero():
    results = {"metric_results": {
        "orders": {"total": 1100, "only_for_internal_use": "internal"},
        "volume": {"total": 2000},
        "span": {"month_count": 3},
        "regions": {"items": [{"key": "甲"}, {"key": "乙"}]},
        "bound": {"computed": {"fraction": 0.125}},
    }}
    cfg = {"_output_target": "docx", "scope_metrics": {"total": "orders", "all": "volume", "trend": "span", "regions": "regions"},
           "sections": {"x": {"blocks": [{"type": "scope", "metric": "bound", "scope":
                       "{month_count}个月{sample_total_all}次，{province_scope}，比例{computed.fraction:ratio}；{unknown}。"}]}}}
    block = cfg["sections"]["x"]["blocks"][0]
    values = scope_preview_values(block, results, cfg)
    assert "scope" in TABLE_BLOCK_TYPES
    assert values["{month_count}"] == "3" and values["{sample_total_all}"] == "2000"
    assert values["{province_scope}"] == "甲、乙" and values["{unknown}"] == "—"
    assert "internal" not in values.values()
    rendered = render_table_section(results, {}, SimpleNamespace(id="x", title="口径"), cfg)
    assert f"3个月2000次，甲、乙，比例{values['{computed.fraction:ratio}']}；—。" in rendered
    assert scope_preview_values(block, {}, cfg)["{sample_total_all}"] == "—"
    assert scope_preview_values({"text": "{sample_total}"}, {"metric_results": {"orders": {"total": 0}}}, cfg)["{sample_total}"] == "0"
    cleared = {**block, "text": ""}
    cfg["sections"]["x"]["blocks"] = [cleared]
    assert "3个月" not in render_table_section(results, {}, SimpleNamespace(id="x", title="口径"), cfg)


def test_matrix_preserves_totals_when_columns_are_hidden_and_empty_columns_align():
    grid = {"items": [{"key": "一|月", "count": 6, "cats": [{"key": "甲|组", "count": 2}, {"key": "乙", "count": 1}]},
                      {"key": "二月", "count": 2, "cats": [{"key": "乙", "count": 2}]}]}
    lines = _matrix(grid, {"sub_name": "cats", "column_limit": 1})
    assert [v.strip() for v in split_table_row(lines[0])] == ["月份", "乙", "合计"]
    assert r"一\|月" in lines[2]
    assert lines[-2] == "| 合计 | 3 | 8 |"
    none = _matrix({"items": [{"key": "一期", "count": 2}]}, {})
    assert [len(split_table_row(line)) for line in none if line.startswith("|")] == [2, 2, 2, 2]


def test_distributed_profiles_have_canvas_renderers():
    import re
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[1]
    src = (root / "web/src/components/BlockRenderer.tsx").read_text(encoding="utf-8")
    supported = set(re.findall(r'case "([a-z_]+)":', src.split("function renderBlock(", 1)[1])) | {"row"}

    def kinds(blocks):
        for block in blocks or []:
            yield str(block.get("type", "table"))
            yield from kinds(block.get("blocks"))

    checked = set()
    for render in root.glob("profiles/*/render.y*ml"):
        content = yaml.safe_load(render.read_text(encoding="utf-8")) or {}
        for section in ((content.get("content_templates") or {}).get("sections") or {}).values():
            checked.update(kinds(section.get("blocks")))
    assert {"count", "enum", "filters"} <= checked
    assert checked <= supported, sorted(checked - supported)
    assert {"scope", "matrix"} <= supported
