from terminator.render.blocks import Table, markdown_to_blocks
from terminator.render.table_section import _matrix


def test_matrix_without_inner_categories_keeps_two_columns_and_full_totals():
    data = {"items": [
        {"key": "2026-01", "count": 4, "by_category": []},
        {"key": "2026-02", "count": 2, "by_category": []},
    ]}
    blocks = markdown_to_blocks("\n".join(_matrix(data, {"outer_label": "月份"})))
    table = next(block for block in blocks if isinstance(block, Table))
    assert table.headers == ("月份", "合计")
    assert table.rows == (("2026-01", "4"), ("2026-02", "2"), ("合计", "6"))


def test_matrix_with_category_limit_keeps_sorted_header_and_uncropped_grand_total():
    raw = {"items": [
        {"key": "一|月", "count": 4, "by_category": [{"key": "甲|组", "count": 2}, {"key": "乙组", "count": 1}]},
        {"key": "二月", "count": 2, "by_category": [{"key": "甲|组", "count": 1}]},
    ]}
    blocks = markdown_to_blocks("\n".join(_matrix(raw, {"column_limit": 1})))
    table = next(block for block in blocks if isinstance(block, Table))
    assert table.headers == ("月份", "甲|组", "合计")
    assert table.rows == (("一|月", "2", "4"), ("二月", "1", "2"), ("合计", "3", "6"))
