from __future__ import annotations

import pytest

from terminator.render.table_section import (
    TableNumbering,
    _apply_refs,
    render_block_title,
)

DATA = {"items": [{"key": "a", "count": 1}], "total": 3}


class _Sec:
    id = "s1"
    title = "订单构成"


def _render(block: dict, *, numbering: dict | None = None, data=None) -> str:
    from terminator.render.table_section import render_table_section

    cfg = {"sections": {"s1": {"blocks": [block]}}}
    if numbering is not None:
        cfg["_numbering"] = TableNumbering(numbering)
    return render_table_section(data or DATA, {}, _Sec(), cfg)


def test_title_unchanged_without_numbering():
    assert render_block_title({"title": "各品类"}, DATA) == ["**各品类**", ""]


def test_render_section_unchanged_without_numbering():
    block = {
        "type": "table",
        "metric": "orders",
        "rows": "items",
        "title": "各品类订单笔数",
        "columns": [{"key": "key", "label": "品类"}, {"key": "count", "label": "笔数"}],
    }
    out = _render(block)
    assert "**各品类订单笔数**" in out
    assert "表 " not in out
    assert "1-1" not in out


def test_numbering_disabled_behaves_like_absent():
    plain = _render({"type": "table", "metric": "orders", "rows": "items", "title": "T"})
    off = _render(
        {"type": "table", "metric": "orders", "rows": "items", "title": "T"},
        numbering={"enabled": False},
    )
    assert plain == off


def test_numbering_increments_within_chapter():
    num = TableNumbering({"enabled": True})
    num.begin_chapter(1)
    assert render_block_title({"title": "甲", "_numbering": num}, DATA)[0] == "**表 1-1 甲**"
    assert render_block_title({"title": "乙", "_numbering": num}, DATA)[0] == "**表 1-2 乙**"


def test_numbering_resets_across_chapters():
    num = TableNumbering({"enabled": True})
    num.begin_chapter(1)
    render_block_title({"title": "甲", "_numbering": num}, DATA)
    render_block_title({"title": "乙", "_numbering": num}, DATA)
    num.begin_chapter(2)
    assert render_block_title({"title": "丙", "_numbering": num}, DATA)[0] == "**表 2-1 丙**"


def test_figure_and_table_counted_separately():
    num = TableNumbering({"enabled": True, "table_prefix": "表", "figure_prefix": "图"})
    num.begin_chapter(1)
    assert render_block_title({"title": "表一", "_numbering": num}, DATA)[0] == "**表 1-1 表一**"
    assert (
        render_block_title({"title": "图一", "kind": "figure", "_numbering": num}, DATA)[0]
        == "**图 1-1 图一**"
    )
    assert render_block_title({"title": "表二", "_numbering": num}, DATA)[0] == "**表 1-2 表二**"


def test_by_chapter_false_gives_plain_index():
    num = TableNumbering({"enabled": True, "by_chapter": False})
    num.begin_chapter(3)
    assert render_block_title({"title": "甲", "_numbering": num}, DATA)[0] == "**表 1 甲**"


def test_custom_prefixes():
    num = TableNumbering({"enabled": True, "table_prefix": "Table"})
    num.begin_chapter(1)
    assert render_block_title({"title": "X", "_numbering": num}, DATA)[0] == "**Table 1-1 X**"


def test_duplicate_title_keeps_first_number():
    num = TableNumbering({"enabled": True})
    num.begin_chapter(1)
    render_block_title({"title": "同名", "_numbering": num}, DATA)
    render_block_title({"title": "同名", "_numbering": num}, DATA)
    assert num.reference("table", "同名") == "表 1-1"


def _ready(**kw) -> TableNumbering:
    num = TableNumbering({"enabled": True, **kw})
    num.begin_chapter(3)
    render_block_title({"title": "内容主题归纳表", "_numbering": num}, DATA)
    return num


def test_table_no_gives_number_only():
    assert _apply_refs("见表 {table_no: 内容主题归纳表}", _ready()) == "见表 3-1"


def test_table_ref_gives_full_label():
    assert _apply_refs("见 {table_ref: 内容主题归纳表}", _ready()) == "见 表 3-1"


def test_double_brace_form_also_works():
    assert _apply_refs("{{table_no: 内容主题归纳表}}", _ready()) == "3-1"


def test_unknown_title_left_as_is():
    assert _apply_refs("{table_ref: 不存在的表}", _ready()) == "{table_ref: 不存在的表}"


def test_refs_not_replaced_during_collect_pass():
    num = TableNumbering({"enabled": True})
    num.begin_chapter(1)
    num.collect_only = True
    render_block_title({"title": "甲", "_numbering": num}, DATA)
    assert _apply_refs("{table_no: 甲}", num) == "{table_no: 甲}"


def test_refs_untouched_when_numbering_disabled():
    off = TableNumbering({})
    assert _apply_refs("{table_no: 甲}", off) == "{table_no: 甲}"


@pytest.mark.parametrize("enabled", [True, False])
def test_section_render_is_stable(enabled):
    block = {"type": "table", "metric": "orders", "rows": "items", "title": "T"}
    num = {"enabled": True} if enabled else None
    assert _render(block, numbering=num) == _render(block, numbering=num)


def test_text_block_reference_resolved_after_table():
    from terminator.render.table_section import render_table_section

    num = TableNumbering({"enabled": True})
    num.begin_chapter(1)
    cfg = {
        "sections": {
            "s1": {
                "blocks": [
                    {"type": "text", "text": "明细见表 {table_no: 明细表}。"},
                    {"type": "table", "metric": "orders", "rows": "items", "title": "明细表"},
                ]
            }
        },
        "_numbering": num,
    }
    num.collect_only = True
    render_table_section(DATA, {}, _Sec(), cfg)
    num.collect_only = False
    num.rewind()
    out = render_table_section(DATA, {}, _Sec(), cfg)
    assert "明细见表 1-1。" in out
    assert "**表 1-1 明细表**" in out


def _chart_block(**kw) -> dict:
    return {
        "type": "chart",
        "metric": "m",
        "rows": "items",
        "label": "key",
        "value": "count",
        "chart_type": "bar",
        **kw,
    }


def test_chart_gets_visible_figure_number():
    out = _render(_chart_block(title="月度趋势"), numbering={"enabled": True})
    assert "**图 1-1 月度趋势**" in out


def test_chart_without_title_gets_no_number():
    out = _render(_chart_block(), numbering={"enabled": True})
    assert "**图 " not in out


def test_chart_output_unchanged_without_numbering():
    plain = _render(_chart_block(title="月度趋势"))
    off = _render(_chart_block(title="月度趋势"), numbering={"enabled": False})
    assert plain == off
    assert "月度趋势" not in plain.split("[图表]")[0]
    assert "**图 " not in plain


def test_chart_and_table_share_one_counter_space_per_kind():
    from terminator.render.table_section import render_table_section

    num = TableNumbering({"enabled": True})
    num.begin_chapter(2)
    cfg = {
        "sections": {
            "s1": {
                "blocks": [
                    {"type": "table", "metric": "m", "rows": "items", "title": "表A"},
                    _chart_block(title="图A"),
                    {"type": "table", "metric": "m", "rows": "items", "title": "表B"},
                ]
            }
        },
        "_numbering": num,
    }
    out = render_table_section({"items": [{"key": "a", "count": 1}]}, {}, _Sec(), cfg)
    assert "**表 2-1 表A**" in out
    assert "**图 2-1 图A**" in out
    assert "**表 2-2 表B**" in out
