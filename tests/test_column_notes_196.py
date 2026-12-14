from __future__ import annotations

from terminator.render.table_section import column_note, render_table_section


class _Sec:
    id = "s1"
    title = "计量"


REPORT = {
    "counters": {
        "items": [{"key": "甲", "count": 10}, {"key": "乙", "count": 20}],
        "total": 30,
    }
}

TABLE = {
    "type": "table",
    "metric": "counters",
    "rows": "items",
    "title": "明细",
    "columns": [{"key": "key", "label": "名称"}, {"key": "count", "label": "数量"}],
}


def _render(block: dict, *, notes: dict | None = None) -> str:
    cfg: dict = {"sections": {"s1": {"blocks": [block]}}}
    if notes is not None:
        cfg["column_notes"] = notes
    return render_table_section(REPORT, {}, _Sec(), cfg)


# ---------- 不配就不出 ----------


def test_no_notes_no_line():
    out = _render(TABLE)
    assert "名称=" not in out
    assert "数量=" not in out


def test_empty_notes_dict_no_line():
    """`column_notes: {}` 和「没配」等价 —— 否则空配置会留一行空说明。"""
    assert _render(TABLE) == _render(TABLE, notes={})


# ---------- 配了就出 ----------


def test_notes_line_after_table():
    out = _render(TABLE, notes={"key": "类目名", "count": "该类的条数"})
    assert "名称=类目名；数量=该类的条数。" in out
    assert out.index("| 甲 |") < out.index("名称=类目名")


def test_note_key_does_not_duplicate_block_note():
    """block 的 `note` 已经有自己那一行，列注不该把它再拼一遍。"""
    block = {**TABLE, "note": "口径见附录"}
    out = _render(block, notes={"key": "类目名"})
    assert out.count("口径见附录") == 1
    assert "名称=类目名。" in out


# ---------- 来源优先级 ----------


def test_column_own_note_wins_over_global():
    out = column_note(
        {"columns": [{"key": "count", "label": "数量", "note": "列自己的"}]},
        {"count": "全局的", "数量": "全局的2"},
    )
    assert out == "数量=列自己的。"


def test_global_note_found_by_key_then_label():
    by_key = column_note({"columns": [{"key": "count", "label": "数量"}]}, {"count": "按key"})
    assert by_key == "数量=按key。"
    by_label = column_note({"columns": [{"key": "count", "label": "数量"}]}, {"数量": "按label"})
    assert by_label == "数量=按label。"


def test_labels_values_resolve():
    """块配置 `labels` 的值是运行时算出来的列名，也要能命中。"""
    assert column_note({"labels": {"a": "甲列"}}, {"甲列": "甲的说明"}) == "甲列=甲的说明。"


# ---------- 去重 ----------


def test_same_column_not_repeated():
    out = column_note(
        {"columns": [{"key": "count", "label": "数量"}]},
        {"count": "按key", "数量": "按label"},
    )
    assert out.count("=") == 1
    assert out == "数量=按key。"    # key 优先，但显示名用 label


def test_labels_does_not_repeat_column_already_covered():
    out = column_note(
        {"columns": [{"key": "count", "label": "数量"}], "labels": {"x": "数量"}},
        {"count": "说明"},
    )
    assert out.count("数量") == 1


# ---------- 只对有表格的块 ----------


def test_text_block_gets_no_column_note():
    out = _render({"type": "text", "text": "一段话"}, notes={"key": "X"})
    assert "=X" not in out


def test_chart_block_gets_no_column_note():
    """图的「列」是图例和轴，不是表格列。"""
    out = _render(
        {"type": "chart", "metric": "counters", "rows": "items", "title": "图"},
        notes={"key": "X"},
    )
    assert "=X" not in out


def test_summary_block_gets_no_column_note():
    out = _render({"type": "summary", "metric": "counters"}, notes={"key": "X"})
    assert "=X" not in out


# ---------- 标点 ----------


def test_trailing_punctuation_normalized():
    """说明自带句号时不再叠一个，最终只有结尾一个 `。`。"""
    assert column_note({"columns": [{"key": "k", "label": "列"}]}, {"k": "说明。"}) == "列=说明。"
    assert column_note({"columns": [{"key": "k", "label": "列"}]}, {"k": "说明；"}) == "列=说明。"


def test_empty_note_text_skipped():
    assert column_note({"columns": [{"key": "k", "label": "列"}]}, {"k": "   "}) == ""


def test_covered_guard_actually_prevents_second_entry():
    """钉住 `covered` 那道判断本身。

    构造方式：同一列既在 `columns` 里（key 命中全局映射），
    它的**显示名**又出现在 `labels` 的值里（label 也命中全局映射）。
    没有 covered 判断时，这一列会出两次。
    """
    block = {
        "columns": [{"key": "count", "label": "数量"}],
        "labels": {"a": "数量"},
    }
    notes = {"count": "按 key 的说明", "数量": "按显示名的说明"}
    out = column_note(block, notes)
    assert out.count("=") == 1, f"同一列出了两次: {out!r}"
    assert out == "数量=按 key 的说明。"


# ---------- 从渲染出的表头认列名 ----------


def test_table_labels_finds_header():
    from terminator.render.table_section import table_labels

    assert table_labels(["**标题**", "", "| store | count |", "| --- | ---: |", "| 西林 | 338 |"]) == [
        "store",
        "count",
    ]


def test_table_labels_ignores_plain_pipes():
    from terminator.render.table_section import table_labels

    # 后面不是分隔线，不算表头
    assert table_labels(["| a | b |", "| c | d |"]) == []
    assert table_labels(["没有表格"]) == []


def test_columns_empty_still_matches_by_rendered_header():
    """`columns` 为空时列名只在成品里 —— 不读它就一条说明都命中不了。"""
    report = {"share": {"items": [{"store": "西林", "count": 338}]}}
    out = render_table_section(
        report,
        {},
        _Sec(),
        {
            "sections": {
                "s1": {"blocks": [{"type": "table", "metric": "share", "rows": "items"}]}
            },
            "column_notes": {"store": "门店名称", "count": "该门店的借阅量"},
        },
    )
    assert "store=门店名称" in out
    assert "count=该门店的借阅量" in out


def test_labels_argument_merged_last():
    """`labels` 参数（运行时表头）作为补充来源。"""
    out = column_note(
        {"columns": [{"key": "k", "label": "已知"}]}, {"已知": "配置的", "推断列": "表头的"}, ["推断列"]
    )
    assert out == "已知=配置的；推断列=表头的。"


def test_rendered_note_wrapped_in_small_with_prefix():
    """成品里的格式：`<small>口径：…</small>`，和 `注：` 那种一致。"""
    out = _render(TABLE, notes={"key": "类目名"})
    assert '<small style="color:#888;font-size:0.85em;">口径：名称=类目名。</small>' in out


def test_rendered_note_absent_when_no_table_data():
    """`columns` 有配置、但一问都答不上时不出空壳「口径：」。"""
    out = _render(TABLE, notes={})
    assert "口径：" not in out
