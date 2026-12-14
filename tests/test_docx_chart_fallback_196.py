from __future__ import annotations

from terminator.render.blocks import Callout, ChartPlaceholder, Figure
from terminator.render.docx_report import _blocks_with_charts, _placeholder_label

PTS = [{"key": "2026-01", "count": 110}, {"key": "2026-02", "count": 120}]


def _placeholder(metric: str = "lib_month_trend", title: str = "月度趋势") -> ChartPlaceholder:
    return ChartPlaceholder(
        text=f"[图表] {metric}|points|key|count|bar|{title}||strict_rows=1"
    )


def _raw(**metrics) -> dict:
    return {"overview": {k: v for k, v in metrics.items()}}


def test_chart_renders_when_data_present(tmp_path):
    raw = _raw(lib_month_trend={"points": PTS})
    out = _blocks_with_charts([_placeholder()], {"raw": raw}, tmp_path, True)
    assert len(out) == 1
    assert isinstance(out[0], Figure)


def test_failed_chart_becomes_visible_callout(tmp_path):
    """有位置、有配置，但没画出来 —— 必须让人看见。"""
    out = _blocks_with_charts([_placeholder()], {"raw": {"overview": {}}}, tmp_path, True)
    assert len(out) == 1, "占位符不能凭空消失"
    assert isinstance(out[0], Callout)
    assert "图表生成失败" in out[0].text
    assert out[0].kind == "warning"


def test_disabled_charts_also_flagged(tmp_path):
    """`charts: false` 是配置选择，不是失败 —— 但也不能一声不响。"""
    out = _blocks_with_charts([_placeholder()], {"raw": _raw()}, tmp_path, False)
    assert len(out) == 1
    assert isinstance(out[0], Callout)
    assert "未启用图表" in out[0].text
    assert out[0].kind == "info"


def test_disabled_and_failed_are_different_messages(tmp_path):
    """两者不能合成一句话：前者是配置，后者要人去查。"""
    off = _blocks_with_charts([_placeholder()], {"raw": {"overview": {}}}, tmp_path, False)
    failed = _blocks_with_charts([_placeholder()], {"raw": {"overview": {}}}, tmp_path, True)
    assert off[0].text != failed[0].text


def test_non_chart_blocks_pass_through(tmp_path):
    from terminator.render.blocks import Paragraph

    blocks = [Paragraph(text="正文"), _placeholder()]
    out = _blocks_with_charts(blocks, {"raw": _raw(lib_month_trend={"points": PTS})}, tmp_path, True)
    assert isinstance(out[0], Paragraph)
    assert isinstance(out[1], Figure)


def test_all_placeholders_accounted_for(tmp_path):
    """每个占位符都要变成「图」或「提示」，一个都不能消失。"""
    blocks = [_placeholder(metric=f"m{i}", title=f"图{i}") for i in range(4)]
    out = _blocks_with_charts(blocks, {"raw": {"overview": {}}}, tmp_path, True)
    assert len(out) == 4
    assert all(isinstance(b, Callout) for b in out)


def test_placeholder_label_prefers_title():
    assert _placeholder_label("[图表] m|r|k|v|bar|月度趋势||strict_rows=1") == "月度趋势"


def test_placeholder_label_falls_back_to_metric():
    assert _placeholder_label("[图表] lib_org_dist|items|key|count|bar") == "lib_org_dist"


def test_placeholder_label_never_empty():
    assert _placeholder_label("[图表]") == "图表"
