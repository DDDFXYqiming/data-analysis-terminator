from __future__ import annotations

import pytest

from terminator.api.header_map import (
    MATCH_ALIAS,
    MATCH_AMBIGUOUS,
    MATCH_EXACT,
    MATCH_NORMALIZED,
    MATCH_UNMATCHED,
    apply,
    normalize,
    suggest,
)

DATA = {
    "field_types": {
        "loan_date": "date",
        "branch_name": "keyword",
        "book_category": "keyword",
        "reader_type": "keyword",
        "title": "keyword",
    },
    "required_fields": ["loan_date", "branch_name", "book_category", "reader_type"],
}


@pytest.mark.parametrize(
    "raw",
    ["Loan Date", "loan_date", "loan-date", "loanDate", "LOAN DATE", " loan_date "],
)
def test_normalize_collapses_writing_styles(raw: str) -> None:
    assert normalize(raw) == "loandate"


def test_normalize_does_not_touch_chinese() -> None:
    assert normalize("借阅日期") == "借阅日期"


def test_exact_match() -> None:
    result = suggest(["loan_date", "branch_name"], DATA)
    by_source = {r["source"]: r for r in result["rows"]}
    assert by_source["loan_date"]["status"] == MATCH_EXACT
    assert by_source["loan_date"]["target"] == "loan_date"


def test_alias_direction_is_source_to_field() -> None:
    data = {**DATA, "field_aliases": {"借阅日期": "loan_date"}}
    result = suggest(["借阅日期"], data)
    row = result["rows"][0]
    assert row["status"] == MATCH_ALIAS, row
    assert row["target"] == "loan_date"


def test_normalized_match_beats_nothing_but_not_alias() -> None:
    result = suggest(["Loan Date"], DATA)
    assert result["rows"][0]["status"] == MATCH_NORMALIZED
    assert result["rows"][0]["target"] == "loan_date"


def test_chinese_header_is_unmatched_not_guessed() -> None:
    headers = ["多出来的列", "借阅日期", "create_time", "分馆名称", "图书类别", "读者类型", "title"]
    result = suggest(headers, DATA)
    by_source = {r["source"]: r for r in result["rows"]}

    for name in ("借阅日期", "分馆名称", "图书类别", "读者类型"):
        assert by_source[name]["status"] == MATCH_UNMATCHED, name
        assert by_source[name]["target"] == "", name

    assert by_source["title"]["status"] == MATCH_EXACT
    assert set(result["missingRequired"]) == {"loan_date", "branch_name", "book_category", "reader_type"}
    assert result["ok"] is False


def test_extra_columns_are_listed_not_silently_dropped() -> None:
    result = suggest(["loan_date", "branch_name", "book_category", "reader_type", "神秘列"], DATA)
    assert "神秘列" in result["extraColumns"]
    assert result["ok"] is True, "多出来的列不该阻塞"


def test_missing_optional_field_does_not_block() -> None:
    result = suggest(["loan_date", "branch_name", "book_category", "reader_type"], DATA)
    assert result["ok"] is True
    assert "title" in result["unusedFields"]


def test_duplicate_columns_become_ambiguous() -> None:
    result = suggest(["loan_date", "loan_date", "branch_name"], DATA)
    loan_rows = [r for r in result["rows"] if r["source"] == "loan_date"]
    assert len(loan_rows) == 2
    assert all(r["status"] == MATCH_AMBIGUOUS for r in loan_rows)


def test_two_sources_to_same_field_is_ambiguous() -> None:
    data = {**DATA, "field_aliases": {"借阅日期": "loan_date"}}
    result = suggest(["loan_date", "借阅日期"], data)
    assert all(r["status"] == MATCH_AMBIGUOUS for r in result["rows"]), result["rows"]


def test_apply_builds_alias_map_only() -> None:
    out = apply({"借阅日期": "loan_date"}, ["借阅日期"], DATA)
    assert out == {"field_aliases": {"借阅日期": "loan_date"}, "ignored": []}


def test_apply_rejects_unknown_field() -> None:
    with pytest.raises(ValueError, match="不存在的字段"):
        apply({"借阅日期": "no_such_field"}, ["借阅日期"], DATA)


def test_apply_rejects_two_sources_to_one_field() -> None:
    with pytest.raises(ValueError, match="两个源列都指向"):
        apply({"a": "loan_date", "b": "loan_date"}, ["a", "b"], DATA)


def test_apply_empty_target_means_ignore() -> None:
    data = {**DATA, "field_aliases": {"多余": "loan_date"}}
    out = apply({"多余": ""}, ["多余"], data)
    assert out["ignored"] == ["多余"]
    assert "多余" not in out["field_aliases"], "忽略的列不该还留在别名表里"


def test_apply_keeps_existing_aliases() -> None:
    data = {**DATA, "field_aliases": {"借阅日期": "loan_date"}}
    out = apply({"分馆": "branch_name"}, ["分馆"], data)
    assert out["field_aliases"]["借阅日期"] == "loan_date"
    assert out["field_aliases"]["分馆"] == "branch_name"


@pytest.mark.parametrize(
    "values,expected",
    [
        (["2026-06-01", "2026/06/02", "2026.6.3"], "datetime"),
        (["2026-06-01 16:00:00", "2026-06-02 08:30"], "datetime"),
        (["1", "2", "-3.5"], "number"),
        (["北湖分馆", "南山分馆"], "text"),
        ([], "empty"),
        (["", "  "], "empty"),
        (["2026-06-01", "5"], "mixed"),
    ],
)
def test_guess_type(values: list[str], expected: str) -> None:
    from terminator.api.header_map import guess_type

    assert guess_type(values) == expected


def test_suggest_attaches_samples_per_column() -> None:
    sample = [
        ["2026-06-28 16:00:00", "北湖分馆"],
        ["2026-06-27 16:00:00", "南山分馆"],
    ]
    result = suggest(["借阅日期", "分馆名称"], DATA, sample)
    rows = {r["source"]: r for r in result["rows"]}
    assert rows["借阅日期"]["samples"] == ["2026-06-28 16:00:00", "2026-06-27 16:00:00"]
    assert rows["借阅日期"]["sampleType"] == "datetime"
    assert rows["分馆名称"]["samples"] == ["北湖分馆", "南山分馆"]
    assert rows["分馆名称"]["sampleType"] == "text"


def test_samples_do_not_change_matching() -> None:
    without = suggest(["借阅日期"], DATA)
    with_samples = suggest(["借阅日期"], DATA, [["2026-06-28 16:00:00"]])
    assert without["rows"][0]["target"] == with_samples["rows"][0]["target"] == ""
    assert without["rows"][0]["status"] == with_samples["rows"][0]["status"] == MATCH_UNMATCHED


def test_samples_shorter_than_headers_is_safe() -> None:
    result = suggest(["a", "b", "c"], {"field_types": {}}, [["1"]])
    assert [r["source"] for r in result["rows"]] == ["a", "b", "c"]
    assert result["rows"][2]["samples"] == []
    assert result["rows"][2]["sampleType"] == "empty"
