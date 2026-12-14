from __future__ import annotations

from terminator.analysis.metrics import metric_module
from terminator.config.schema import MetricDefinition, SectionSpec
from terminator.render.renderers import (
    render_daily_anomaly_actions,
    render_daily_overall,
    render_daily_title,
    render_daily_top_problems,
)


def _hit(timestamp: str, problem: str, category: str = "借阅体验", appeal: str = "") -> dict:
    return {
        "_source": {
            "timestamp": timestamp,
            "label": problem,
            "category": category,
            "excerpt": appeal or problem,
            "action": "复核分类",
        }
    }


def test_daily_top_problems_computes_cumulative_current_and_share():
    mod = metric_module("daily_top_problems")
    definition = MetricDefinition(
        id="daily_top_problems",
        module="daily_top_problems",
        params={"top_n": 2},
    )
    response = {
        "hits": {
            "hits": [
                _hit("2026-06-02T09:00:00", "A", "馆藏检索"),
                _hit("2026-06-02T10:00:00", "B", "借阅体验"),
                _hit("2026-06-03T09:00:00", "A", "馆藏检索"),
                _hit("2026-06-03T10:00:00", "A", "馆藏检索"),
                _hit("2026-06-03T11:00:00", "B", "借阅体验"),
            ]
        }
    }

    result = mod.normalize(definition, response, {"start_date": "2026-06-03", "end_date": "2026-06-04"})

    assert result["daily_total"] == 3
    assert result["previous_total"] == 2
    assert result["daily_growth_pct"] == 50.0
    assert result["items"][0]["problem"] == "A"
    assert result["items"][0]["cumulative_count"] == 1
    assert result["items"][0]["current_count"] == 2
    assert result["items"][0]["share_pct"] == 66.7


def test_daily_anomaly_warning_detects_window_and_growth():
    mod = metric_module("daily_anomaly_warning")
    definition = MetricDefinition(
        id="daily_anomaly_warning",
        module="daily_anomaly_warning",
        params={
            "window_minutes": 30,
            "window_threshold": 3,
            "growth_threshold_pct": 30,
            "min_growth_count": 2,
        },
    )
    response = {
        "hits": {
            "hits": [
                _hit("2026-06-02T09:00:00", "A"),
                _hit("2026-06-03T09:00:00", "A"),
                _hit("2026-06-03T09:10:00", "A"),
                _hit("2026-06-03T09:20:00", "A"),
                _hit("2026-06-03T10:00:00", "B"),
                _hit("2026-06-03T11:00:00", "B"),
            ]
        }
    }

    result = mod.normalize(definition, response, {"start_date": "2026-06-03", "end_date": "2026-06-04"})
    by_label = {event["label"]: event for event in result["events"]}

    assert by_label["A"]["trigger_type"] == "window_and_growth"
    assert by_label["A"]["window_peak"] == 3
    assert by_label["A"]["growth_pct"] == 200.0
    assert by_label["B"]["trigger_type"] == "growth"
    assert result["summary"]["total"] == 2


def test_daily_renderers_emit_template_sections():
    report_data = {
        "total": 5,
        "provinces": [{"name": "广东"}, {"name": "四川"}],
        "raw": {
            "daily": {
                "daily_top_problems": {
                    "daily_total": 3,
                    "daily_growth_pct": 50,
                    "items": [
                        {
                            "rank": 1,
                            "problem": "A",
                            "brief": "问题表现",
                            "category": "馆藏检索",
                            "cumulative_count": 1,
                            "current_count": 2,
                            "share_pct": 66.7,
                            "optimization": "优化建议",
                        }
                    ],
                },
                "daily_anomaly_warning": {
                    "params": {"window_minutes": 30, "window_threshold": 10, "growth_threshold_pct": 30},
                    "events": [{"label": "A", "window_peak": 12, "growth_pct": 50.0}],
                },
            }
        },
    }
    config = {
        "report_title": "日报标题",
        "report_date_text": "（2026年6月12日）",
        "daily_overall_template": "当日合计 {total} 件，{growth_text}，重点：{top_issue_text}，省份：{province_text}。",
        "daily_action_template": "处理 {labels}",
    }

    title = render_daily_title(report_data, {}, SectionSpec("title", "报告标题", "daily_title"), config)
    overall = render_daily_overall(
        report_data, {}, SectionSpec("overall", "一、当日整体概况", "daily_overall"), config
    )
    top = render_daily_top_problems(
        report_data, {}, SectionSpec("top", "二、TOP高频问题汇总", "daily_top_problems"), config
    )
    warning = render_daily_anomaly_actions(
        report_data, {}, SectionSpec("warn", "三、异动预警及落地推进", "daily_anomaly_actions"), config
    )

    assert "# 日报标题" in title
    assert "_（2026年6月12日）_" in title
    assert "一、当日整体概况" in overall
    assert "| 1 | A | 问题表现 | 馆藏检索 | 1 | 2 | 66.7% | 优化建议 |" in top
    assert "预警规则" in warning
    assert "处理 A" in warning

