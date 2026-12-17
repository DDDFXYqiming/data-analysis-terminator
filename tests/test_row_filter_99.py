from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from terminator.api.profile_plan import validate_profile_plan
from terminator.render.table_section import render_table_section
from terminator.render.xlsx_ledger import preview_sheet


def render(rows, *blocks):
    section = SimpleNamespace(id="s", title="首位场景")
    return render_table_section(
        {"m": {"id": "m", "items": rows}}, {}, section,
        {"sections": {"s": {"blocks": [{"metric": "m", **block} for block in blocks]}}},
    )


COLUMNS = [{"key": "key", "label": "地区"}]
GTE = {"key": "share_pct", "op": "gte", "value": 40}


def test_threshold_before_limit_and_formatting_does_not_change_other_table():
    rows = [{"key": name, "share_pct": value} for name, value in
            [("甲", 39.999), ("乙", 40), ("丙", "41.5"), ("丁", 80)]]
    original = deepcopy(rows)
    first = {"row_filter": GTE, "limit": 2,
             "columns": [*COLUMNS, {"key": "share_pct", "format": "percent"}]}
    output = render(rows, first, {"title": "不筛选", "columns": COLUMNS, "limit": 2})
    filtered, all_rows = output.split("**不筛选**")
    assert [line for line in filtered.splitlines() if "%" in line] == ["| 乙 | 40.00% |", "| 丙 | 41.50% |"]
    assert "| 甲 |" in all_rows and "| 乙 |" in all_rows and "| 丙 |" not in all_rows
    assert rows == original


def test_contains_is_literal_and_can_use_non_display_column():
    rows = [{"key": "甲", "desc": "平价书屋"}, {"key": "乙", "desc": "书.屋"},
            {"key": "丙", "desc": ["书.屋"]}, {"key": "丁", "desc": "书.屋 2"}]
    block = {"row_filter": {"key": "desc", "op": "contains", "value": "书.屋"},
             "limit": 1, "columns": COLUMNS}
    output = render(rows, block).splitlines()
    assert [line for line in output if line.startswith("| ")][2:] == ["| 乙 |"]
    assert output[-1] == "共 2 条，按数据原始顺序展示前 1 条。"
    assert render(rows, dict(block, show_limit_note=False)).splitlines()[-1] == "| 乙 |"
    assert preview_sheet({"items": rows}, block) == (["地区"], [["乙"]])


@pytest.mark.parametrize(("op", "wanted"), [
    ("gt", ["丙"]), ("gte", ["乙", "丙"]), ("lt", ["甲"]), ("lte", ["甲", "乙"]),
])
def test_numeric_comparisons_include_zero_but_not_missing_or_nonfinite(op, wanted):
    rows = [{"key": key, "v": v} for key, v in [
        ("甲", -1), ("乙", 0), ("丙", "1"), ("错", True), ("错", False),
        ("错", None), ("错", ""), ("错", "不明"), ("错", float("nan")), ("错", "inf"), ("错", "-inf"),
    ]] + [{"key": "错"}]
    block = {"row_filter": {"key": "v", "op": op, "value": 0}, "columns": COLUMNS}
    assert [s for s in render(rows, block).splitlines() if s.startswith("| ")][2:] == [
        f"| {key} |" for key in wanted
    ]


def test_dot_paths_match_column_lookup_including_literal_dotted_key_and_index():
    rows = [{"key": "甲", "top": [{"pct": 35}], "top.0.pct": 40},
            {"key": "乙", "top": [{"pct": 45}]}, {"key": "丙", "top": []}]
    block = {"row_filter": {**GTE, "key": "top.0.pct"}, "columns": COLUMNS}
    result = render(rows, block)
    assert "| 甲 |" in result and "| 乙 |" in result and "| 丙 |" not in result


def test_no_match_uses_existing_empty_text_without_exposing_rows():
    out = render([{"key": "甲", "share_pct": 39}], {"row_filter": GTE, "empty_text": "没有达到四成的地区"})
    assert "没有达到四成的地区" in out and "甲" not in out and "|" not in out


def test_dictionary_source_and_automatic_columns():
    out = render({"甲": 1, "乙": 2}, {"row_filter": {"key": "count", "op": "gt", "value": 1}})
    assert "| key | count |" in out and "| 乙 | 2 |" in out and "| 甲 |" not in out


@pytest.mark.parametrize("bad", [
    None, [], {}, {**GTE, "extra": 0}, {**GTE, "key": " "}, {**GTE, "op": ["gt"]},
    {**GTE, "op": "unknown"}, {**GTE, "value": True}, {**GTE, "value": "40%"},
    {**GTE, "value": float("inf")}, {"key": "key", "op": "contains", "value": ""},
])
def test_invalid_rule_does_not_fall_back_to_the_full_table_even_with_no_rows(bad):
    with pytest.raises(ValueError, match="row_filter"):
        render([], {"row_filter": bad})


def test_plan_checks_the_filter_before_creation():
    block = {"type": "table", "metric": "m", "row_filter": GTE}
    plan = {"name": "check_filter", "fields": [{"name": "area", "type": "string", "role": "display"}],
            "metrics": [{"id": "m", "module": "terms_distribution", "field": "area"}],
            "chapters": [{"id": "c", "title": "分组", "sections": [
                {"id": "s", "title": "占比", "renderer": "table_section", "metrics": ["m"]}]}],
            "sections": {"s": {"blocks": [block]}}}
    assert not validate_profile_plan(plan)["findings"]
    block["row_filter"] = {**GTE, "op": "invalid"}
    findings = validate_profile_plan(plan)["findings"]
    assert [(f["kind"], f["where"]) for f in findings] == [("bad_row_filter", "sections.s.blocks[0].row_filter")]


def test_explicit_source_is_not_replaced_by_unrelated_rows():
    data = {"items": [{"key": "不能借用", "share_pct": 90}], "specific": []}
    for key in ("specific", "missing"):
        block = {"rows": key, "columns": COLUMNS, "row_filter": GTE, "empty_text": "筛选后无记录"}
        assert "筛选后无记录" in render(data["items"], block)
        assert preview_sheet(data, block) == (["地区"], [])


def test_preview_shows_the_same_nested_value_it_filtered():
    data = {"members": {"items": [{"top": [{"pct": 40}]}, {"top": [{"pct": 39}]}]}}
    block = {"rows": "members.items", "columns": [{"key": "top.0.pct"}],
             "row_filter": {**GTE, "key": "top.0.pct"}}
    assert preview_sheet(data, block) == (["top.0.pct"], [[40]])


def test_unsupported_kinds_do_not_ignore_rule():
    with pytest.raises(ValueError, match="row_filter"):
        render([], {"type": "ranked", "row_filter": GTE})
    with pytest.raises(ValueError, match="row_filter"):
        preview_sheet({}, {"nested": "points", "row_filter": GTE})
