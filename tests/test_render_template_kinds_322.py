from __future__ import annotations

from types import SimpleNamespace

import pytest

from terminator.render.table_section import (
    TableNumbering,
    _render_text,
    _scope_text,
    format_scalar,
    render_table_section,
)


# ---------- 格式名 ----------


@pytest.mark.parametrize(
    "kind, value, expected",
    [
        ("wan", 1422151, "142.2万"),
        # 不足一万写原数：中文报告里「万」是量级词，写「0.8万」要读者换算回去
        ("wan", 8500, "8,500"),
        ("pct", 61.01, "61.01%"),
        ("pct2", 61.01, "61.01%"),
        # `share` 是 0~1 的小数，`pct` 是已乘 100 的百分数 —— 混用会把 61% 印成 6100%
        ("share", 0.6101, "61.01%"),
        ("pct1", 61.04, "61.0%"),
        ("signpct", -11.95, "-11.95%"),
        ("signpct", 8.5, "+8.50%"),
        # `dirpct` 是句子里的读法，不只是一个符号
        ("dirpct", 12.345, "上升12.35%"),
        ("dirpct", -12.345, "下降12.35%"),
        ("dirpct", 0, "上升0.00%"),
        ("int", 2330938, "2,330,938"),
        ("float", 3.14159, "3.14"),
    ],
)
def test_format_scalar(kind, value, expected):
    assert format_scalar(value, kind) == expected


def test_unknown_kind_returns_empty_so_caller_falls_back():
    """不认识的格式名不能吃掉值 —— 返回空串让调用方走通用格式化。"""
    assert format_scalar(1234, "no_such_kind") == ""


# ---------- 带格式的占位符 ----------


def test_render_text_supports_format_spec():
    """`pct2` 自带 `%`，模板里不要再写一个 —— 那是配置的写法，不是实现的锅。"""
    out = _render_text("累计{total:wan}单、占{share:pct2}", {"total": 1422151, "share": 61.01})
    assert out == "累计142.2万单、占61.01%"


def test_render_text_still_handles_plain_placeholder():
    out = _render_text("共{covered_count}单", {"covered_count": 4321})
    assert out == "共4,321单"


def test_render_text_missing_field_becomes_dash_even_with_format():
    assert _render_text("{nope:wan}单", {}) == "—单"


# ---------- 本块字段 ----------


def _section():
    return SimpleNamespace(id="s1", title="测试章节")


def _data():
    return {
        "m_rows": {
            "id": "m_rows",
            "rows": [{"key": "青岚省", "count": 1422151}],
            "group_summary_rows": [{"group": "市场类", "total": 1422151, "mom_pct": -12.3456}],
        }
    }


def _render(blocks):
    return render_table_section(
        _data(), {}, _section(), {"sections": {"s1": {"blocks": blocks}}}
    )


def test_text_block_resolves_its_own_metric_fields():
    out = _render([
        {
            "type": "text",
            "metric": "m_rows",
            "text": "首位是{rows.0.key}，{rows.0.count}单。",
        }
    ])
    assert "首位是青岚省，1,422,151单。" in out
    assert "{" not in out


def test_text_block_supports_format_on_own_fields():
    out = _render([
        {"type": "text", "metric": "m_rows", "text": "环比{group_summary_rows.0.mom_pct:dirpct}。"}
    ])
    assert "环比下降12.35%。" in out


def test_text_block_resolves_field_from_another_metric():
    """句子引用别家指标的字段也要能取到（前缀扫全份 metric_results）。"""
    out = _render([
        {"type": "text", "metric": "m_other", "text": "最大类目是{group_summary_rows.0.group}。"}
    ])
    assert "最大类目是市场类。" in out
    assert "{" not in out


def test_text_block_missing_field_is_dash_not_raw_placeholder():
    """取不到就是「—」，不许把 `{...}` 漏进成品 —— 用户不该看到模板语法。"""
    out = _render([{"type": "text", "metric": "m_rows", "text": "不存在的 {nope} 与 {nope2:wan}"}])
    assert "{" not in out
    assert "不存在的 — 与 —" in out


def test_scope_text_keeps_raw_date_for_lead_lines():
    out = _scope_text("最新 {latest.month}", {}, {"latest": {"month": "2026-11"}})
    assert out == "最新 2026-11"


def test_scope_text_does_not_eat_global_placeholder_with_format():
    """四个全局键带格式时也该走格式化，不能落回「—」。"""
    out = _scope_text("{month_count}", {"month_trend_stats": {"month_count": 2}})
    assert out == "2"


# ---------- 矩阵表编号 ----------


def _numbering():
    n = TableNumbering({"enabled": True, "table_prefix": "表", "by_chapter": True})
    n.begin_chapter(2)
    return n


def test_matrix_block_gets_number_and_title():
    n = _numbering()
    data = {
        "m_matrix": {
            "items": [
                {"key": "2026-09", "by_slot": [{"key": "上午", "count": 10}]},
            ]
        }
    }
    out = render_table_section(
        data,
        {},
        _section(),
        {
            "sections": {
                "s1": {
                    "blocks": [
                        {
                            "type": "matrix",
                            "metric": "m_matrix",
                            "rows": "items",
                            "sub_name": "by_slot",
                            "title": "月份×提单时段交叉表",
                        }
                    ]
                }
            },
            "_numbering": n,
        },
    )
    assert "**表 2-1 月份×提单时段交叉表**" in out


def test_matrix_block_registers_number_for_body_reference():
    """正文里「见表 X」必须拿到 matrix 的号，而不是原样漏出。"""
    n = _numbering()
    data = {
        "m_matrix": {"items": [{"key": "2026-09", "by_slot": [{"key": "上午", "count": 10}]}]},
    }

    def build():
        return render_table_section(
            data,
            {},
            _section(),
            {
                "sections": {
                    "s1": {
                        "blocks": [
                            {
                                "type": "text",
                                "text": "各月份分档见表 {table_no:月份×提单时段交叉表}。",
                            },
                            {
                                "type": "matrix",
                                "metric": "m_matrix",
                                "rows": "items",
                                "sub_name": "by_slot",
                                "title": "月份×提单时段交叉表",
                            },
                        ]
                    }
                },
                "_numbering": n,
            },
        )

    # 两遍扫描：第一遍登记，第二遍替换
    n.collect_only = True
    build()
    n.collect_only = False
    n.rewind()
    out = build()
    assert "各月份分档见表 2-1。" in out
    assert "table_no" not in out


def test_empty_matrix_still_takes_its_number():
    """空表也要占号，否则后面所有表整体错一位。"""
    n = _numbering()
    data = {"m_matrix": {"items": []}}
    out = render_table_section(
        data,
        {},
        _section(),
        {
            "sections": {
                "s1": {
                    "blocks": [
                        {
                            "type": "matrix",
                            "metric": "m_matrix",
                            "rows": "items",
                            "sub_name": "by_slot",
                            "title": "月度交叉表",
                            "empty_text": "暂无数据。",
                        }
                    ]
                }
            },
            "_numbering": n,
        },
    )
    assert "**表 2-1 月度交叉表**" in out
    assert "暂无数据。" in out


def test_matrix_without_numbering_keeps_old_output_shape():
    """没配编号时行为不变：只出粗体标题，不加号。"""
    data = {"m_matrix": {"items": [{"key": "2026-09", "by_slot": [{"key": "上午", "count": 10}]}]}}
    out = render_table_section(
        data,
        {},
        _section(),
        {
            "sections": {
                "s1": {
                    "blocks": [
                        {
                            "type": "matrix",
                            "metric": "m_matrix",
                            "rows": "items",
                            "sub_name": "by_slot",
                            "title": "月度交叉表",
                        }
                    ]
                }
            }
        },
    )
    assert "**月度交叉表**" in out
    assert "表 1-" not in out and "表 2-" not in out


# ---------- note 里的引用 ----------


def test_note_resolves_table_reference():
    n = _numbering()
    data = {"m_rows": {"rows": [{"key": "甲", "count": 1}]}}

    def build():
        return render_table_section(
            data,
            {},
            _section(),
            {
                "sections": {
                    "s1": {
                        "blocks": [
                            {
                                "type": "table",
                                "metric": "m_rows",
                                "title": "明细表",
                                "note": "兜底口径另见表 {table_no:明细表}；本条说明本身也要出现。",
                            }
                        ]
                    }
                },
                "_numbering": n,
            },
        )

    n.collect_only = True
    build()
    n.collect_only = False
    n.rewind()
    out = build()
    assert "表 2-1" in out
    assert "table_no" not in out
    assert "本条说明本身也要出现" in out
