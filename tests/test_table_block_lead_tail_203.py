from __future__ import annotations

from types import SimpleNamespace

from terminator.render.table_section import render_table_section


def _section():
    return SimpleNamespace(id="s1", title="测试章节")


def _data():
    return {
        "sample_total": {"total": 9876},
        "province_dist": {"rows": [{"province": "青岚省"}]},
        "m_sum": {"id": "m_sum", "text": "本期摘要正文"},
        "m_tbl": {
            "id": "m_tbl",
            "covered_count": 4321,
            "sample_size": 9876,
            "latest": {"month": "2026-11", "ratio": 0.817},
            "rows": [{"k": "甲", "v": 1}, {"k": "乙", "v": 2}],
        },
    }


def _render(blocks, data=None):
    return render_table_section(data or _data(), {}, _section(), {"sections": {"s1": {"blocks": blocks}}})


# ---------- 基本语义 ----------


def test_lead_before_block_and_tail_after():
    out = _render([
        {"type": "table", "metric": "m_tbl", "lead": "表前引导", "tail": "表后说明"},
    ])
    assert out.index("表前引导") < out.index("| k | v |")
    assert out.index("| 乙 | 2 |") < out.index("表后说明")


def test_tail_comes_after_note():
    """`note` 是表格自己的脚注，`tail` 是块之后的话 —— 后者必须更靠后。"""
    out = _render([
        {"type": "table", "metric": "m_tbl", "note": "这是一条注释", "tail": "表后说明"},
    ])
    assert out.index("注：这是一条注释") < out.index("表后说明")


def test_summary_tail_is_not_duplicated():
    """`summary` 分支有自己的 `continue`，主流程末尾那段不该再跑一次。"""
    out = _render([
        {"type": "summary", "metric": "m_sum", "tail": "摘要之后"},
    ])
    assert out.count("摘要之后") == 1


def test_table_tail_is_not_duplicated():
    out = _render([
        {"type": "table", "metric": "m_tbl", "tail": "表后说明"},
    ])
    assert out.count("表后说明") == 1


# ---------- 占位符 ----------


def test_lead_can_reference_block_metric_fields():
    """引导句引用的常是本块指标自己的字段。"""
    out = _render([{"type": "table", "metric": "m_tbl", "lead": "覆盖 {covered_count} 单"}])
    assert "覆盖 4,321 单" in out


def test_lead_supports_dotted_path_and_float():
    out = _render([{"type": "table", "metric": "m_tbl", "lead": "最新 {latest.month} 占比 {latest.ratio}"}])
    assert "最新 2026-11" in out
    assert "0.82" in out  # 浮点两位


def test_missing_field_becomes_dash_not_raw_placeholder():
    """取不到必须显示 `—`，不能让 `{nope}` 原样漏进成品。"""
    out = _render([{"type": "table", "metric": "m_tbl", "tail": "不存在的 {nope}"}])
    assert "不存在的 —" in out
    assert "{nope}" not in out


def test_scope_keys_still_win_over_block_fields():
    """全局 scope 键（`sample_total` 等）不能被块字段遮住。"""
    out = _render([{"type": "table", "metric": "m_tbl", "lead": "总量 {sample_total} 单"}])
    assert "总量 9876 单" in out


# ---------- 向后兼容（这条最关键） ----------

OLD_CONFIG = {
    "scope": "覆盖 {sample_total} 单",
    "blocks": [
        {"type": "text", "text": "纯文本块，范围 {province_scope}"},
        {"type": "summary", "metric": "m_sum"},
        {"type": "table", "metric": "m_tbl", "note": "老注释"},
        {"type": "template", "metric": "m_tbl", "text": "模板块 {k}"},
    ],
}


def test_config_without_lead_tail_adds_nothing():
    """老配置不该多出任何行。"""
    out = render_table_section(_data(), {}, _section(), {"sections": {"s1": OLD_CONFIG}})
    # 老配置的正常内容都在
    assert "本期摘要正文" in out
    assert "注：老注释" in out
    assert "数据范围：覆盖 9876 单" in out


def test_text_block_ignores_lead_tail():
    out = _render([{"type": "text", "text": "正文", "lead": "不该出现", "tail": "也不该出现"}])
    assert "不该出现" not in out
    assert "也不该出现" not in out
