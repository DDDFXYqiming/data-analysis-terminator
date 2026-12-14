from __future__ import annotations

from typing import Any

import pytest

from terminator.data.importer import _build_doc_id


ROW = {"loan_date": "2026-06-28", "branch_name": "北湖分馆", "book_category": "少儿读物"}


# ---------- id 稳定性 ----------


def test_same_row_same_id() -> None:
    """同一行内容 → 同一个 id。这是「重试不重复写入」的全部基础。"""
    assert _build_doc_id(dict(ROW)) == _build_doc_id(dict(ROW))


def test_field_order_does_not_matter() -> None:
    """字段顺序不同也必须算出同一个 id —— ES 回的 `_source` 键序不保证。"""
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
    """id 会进 URL（`/index/_doc/<id>`），不能带斜杠和空格。"""
    doc_id = _build_doc_id(ROW)
    assert doc_id.isalnum()
    assert len(doc_id) == 32  # md5 hex


def test_none_and_nan_do_not_break_id() -> None:
    for value in (None, "nan", "", float("nan")):
        row = dict(ROW, branch_code=value)
        assert _build_doc_id(row, ["branch_code"]) == _build_doc_id(row)


# ---------- 同一文件内的重复行 ----------


def _ids_for(rows: list[dict[str, Any]]) -> list[str]:
    """模拟 `_bulk_import_chunk` 里那段 id 分配（不走 ES，只验 id 逻辑）。"""
    seen: dict[str, int] = {}
    out = []
    for record in rows:
        base = _build_doc_id(record)
        occurrence = seen.get(base, 0)
        seen[base] = occurrence + 1
        out.append(base if occurrence == 0 else f"{base}#dup{occurrence}")
    return out


def test_duplicate_rows_in_file_both_kept() -> None:
    """**文件里本来就有的两条相同行，必须都留下。**

    同一天同一个人借了两本同名的书是真事。合并成一条是静默少数据 ——
    和「重试重复写入」是同一枚硬币的两面，修一边不能坏另一边。
    """
    ids = _ids_for([ROW, dict(ROW), {"loan_date": "2026-06-27", "branch_name": "南山分馆"}])
    assert len(set(ids)) == 3, ids


def test_reexport_same_file_gives_same_ids() -> None:
    """同一份文件导两次，两次算出的 id 列表必须逐一相等 —— 这样 ES 才会覆盖。"""
    rows = [ROW, dict(ROW), {"loan_date": "2026-06-27", "branch_name": "南山分馆"}]
    assert _ids_for(rows) == _ids_for(rows)


def test_no_duplicates_for_distinct_rows() -> None:
    """反向：内容都不同时不该加 `#dup` 后缀。"""
    ids = _ids_for([ROW, {"loan_date": "2026-06-27", "branch_name": "南山分馆"}])
    assert not any("#dup" in i for i in ids)


# ---------- 别名保存的纯逻辑 ----------


def test_apply_mapping_direction() -> None:
    """`apply` 产出的别名方向是「源表头 → 内部名」（写档案时必须是这个方向）。"""
    from terminator.api.header_map import apply

    out = apply({"借阅日期": "loan_date"}, ["借阅日期"], {"field_types": {"loan_date": "date"}})
    assert out["field_aliases"] == {"借阅日期": "loan_date"}


def test_apply_ignored_columns_listed() -> None:
    """用户明确「不使用这一列」的要单独记，不能静默丢。"""
    from terminator.api.header_map import apply

    data = {"field_types": {"loan_date": "date"}, "field_aliases": {"多余": "loan_date"}}
    out = apply({"多余": ""}, ["多余"], data)
    assert out["ignored"] == ["多余"]
    assert "多余" not in out["field_aliases"]
