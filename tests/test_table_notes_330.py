from __future__ import annotations

from types import SimpleNamespace

from terminator.render.blocks import Table, markdown_to_blocks, to_html
from terminator.render.table_section import render_table_section

def _section():
    return SimpleNamespace(id="orders", title="订单")


def _render(block, data, *, column_notes=None):
    return render_table_section(
        {"orders": data},
        {},
        _section(),
        {
            "sections": {"orders": {"blocks": [block]}},
            "column_notes": {"amount": "不含退款", "hidden": "不应出现"} if column_notes is None else column_notes,
        },
    )


def test_table_notes_use_metadata_and_only_visible_column_notes():
    block = {
        "type": "table",
        "metric": "orders",
        "rows": "items",
        "columns": [
            {"key": "name", "label": "门店"},
            {"key": "amount", "label": "金额", "note": "含税"},
        ],
        "source_note": "订单汇总",
        "filter_note": "已支付",
        "note": "已剔除取消订单",
    }
    data = {
        "items": [{"name": "甲店", "amount": 12}],
        "period_min": {"value_as_string": "2026-02-01"},
        "period_max": {"value_as_string": "2026-02-28"},
    }
    out = _render(block, data)
    assert out.count("来源：订单汇总") == 1
    assert "统计期：2026-02-01 至 2026-02-28" in out
    assert "筛选口径：已支付" in out
    assert "注：已剔除取消订单" in out
    assert "口径：门店=含税。" not in out
    assert "口径：金额=含税。" in out
    assert "不含退款" not in out
    assert "不应出现" not in out
    assert out.index("| 甲店 |") < out.index("来源：订单汇总") < out.index("注：已剔除取消订单") < out.index("口径：金额=含税")


def test_explicit_period_overrides_metadata_and_old_tables_add_no_note():
    data = {"items": [{"name": "甲店", "amount": 12}], "month": "2026-03"}
    explicit = _render(
        {"type": "table", "metric": "orders", "rows": "items", "columns": [
            {"key": "name", "label": "门店"}, {"key": "amount", "label": "金额"},
        ], "period_note": "2026-02-01 至 2026-02-28"},
        data,
    )
    assert "统计期：2026-02-01 至 2026-02-28" in explicit
    assert "2026-03" not in explicit
    old = _render(
        {"type": "table", "metric": "orders", "rows": "items", "columns": [
            {"key": "name", "label": "门店"}, {"key": "amount", "label": "金额"},
        ]},
        {"items": [{"name": "甲店", "amount": 12}]},
        column_notes={},
    )
    assert "<small" not in old


def test_html_table_keeps_all_notes_below_the_table():
    markdown = (
        "| 门店 | 金额 |\n| --- | ---: |\n| 甲店 | 12 |\n\n"
        '<small style="color:#888;font-size:0.85em;">来源：订单汇总 · 统计期：2026-02</small>\n\n'
        '<small style="color:#888;font-size:0.85em;">口径：金额=含税。</small>\n'
    )
    blocks = markdown_to_blocks(markdown)
    assert len(blocks) == 1 and isinstance(blocks[0], Table)
    assert blocks[0].note == "来源：订单汇总 · 统计期：2026-02\n口径：金额=含税。"
    rendered = to_html(blocks)
    assert rendered.count('class="table-note"') == 1
    assert "来源：订单汇总 · 统计期：2026-02<br/>口径：金额=含税。" in rendered
