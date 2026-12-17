from __future__ import annotations

from typing import Any

import pytest

from terminator.data.importer import _build_doc_id


ROW = {"loan_date": "2026-06-28", "branch_name": "北湖分馆", "book_category": "少儿读物"}


def test_same_row_same_id() -> None:
    assert _build_doc_id(dict(ROW)) == _build_doc_id(dict(ROW))


def test_field_order_does_not_matter() -> None:
    reordered = {"book_category": "少儿读物", "loan_date": "2026-06-28", "branch_name": "北湖分馆"}
    assert _build_doc_id(reordered) == _build_doc_id(ROW)


def test_different_content_different_id() -> None:
    other = dict(ROW, branch_name="南山分馆")
    assert _build_doc_id(other) != _build_doc_id(ROW)


def test_identity_fields_override_content_hash() -> None:
    fields = ["branch_code", "loan_date"]
    row = dict(ROW, branch_code="B1")
    key = _build_doc_id(row, fields)
    assert key == _build_doc_id(dict(row, amount=12), fields)
    assert key != _build_doc_id(dict(row, branch_code="B2"), fields)
    assert key != _build_doc_id(dict(row, loan_date="2026-06-29"), fields)
    assert _build_doc_id(row, ["branch_code"]) == _build_doc_id({"branch_code": "B1"}, ["branch_code"])
    assert _build_doc_id(ROW, fields) == _build_doc_id(ROW)


def test_id_is_url_safe() -> None:
    doc_id = _build_doc_id(ROW)
    assert doc_id.isalnum()
    assert len(doc_id) == 32


def test_none_and_nan_do_not_break_id() -> None:
    for value in (None, "nan", "", float("nan")):
        row = dict(ROW, branch_code=value)
        assert _build_doc_id(row, ["branch_code"]) == _build_doc_id(row)


def _ids_for(rows: list[dict[str, Any]]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for record in rows:
        base = _build_doc_id(record)
        occurrence = seen.get(base, 0)
        seen[base] = occurrence + 1
        out.append(base if occurrence == 0 else f"{base}#dup{occurrence}")
    return out


def test_duplicate_rows_in_file_both_kept() -> None:
    ids = _ids_for([ROW, dict(ROW), {"loan_date": "2026-06-27", "branch_name": "南山分馆"}])
    assert len(set(ids)) == 3, ids


def test_reexport_same_file_gives_same_ids() -> None:
    rows = [ROW, dict(ROW), {"loan_date": "2026-06-27", "branch_name": "南山分馆"}]
    assert _ids_for(rows) == _ids_for(rows)


def test_no_duplicates_for_distinct_rows() -> None:
    ids = _ids_for([ROW, {"loan_date": "2026-06-27", "branch_name": "南山分馆"}])
    assert not any("#dup" in i for i in ids)


def test_apply_mapping_direction() -> None:
    from terminator.api.header_map import apply

    out = apply({"借阅日期": "loan_date"}, ["借阅日期"], {"field_types": {"loan_date": "date"}})
    assert out["field_aliases"] == {"借阅日期": "loan_date"}


def test_apply_ignored_columns_listed() -> None:
    from terminator.api.header_map import apply

    data = {"field_types": {"loan_date": "date"}, "field_aliases": {"多余": "loan_date"}}
    out = apply({"多余": ""}, ["多余"], data)
    assert out["ignored"] == ["多余"]
    assert "多余" not in out["field_aliases"]
