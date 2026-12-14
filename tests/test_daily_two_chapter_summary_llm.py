from __future__ import annotations

from terminator.analysis.metrics.standalone import daily_two_chapter_summary as mod
from terminator.config.schema import MetricDefinition


def test_validate_llm_quotes_maps_fragment_to_original():
    summaries = [
        "读者询问如何在线续借一本书",
        "读者表示架上找不到预约图书",
    ]

    result = mod._validate_llm_quotes(["找不到预约图书"], summaries, required=True)

    assert result == ["读者表示架上找不到预约图书"]


def test_validate_llm_quotes_rejects_rewritten_quote_when_required():
    summaries = ["读者询问如何在线续借一本书"]

    result = mod._validate_llm_quotes(["想知道能否延长借期"], summaries, required=True)

    assert result == []


def test_validate_llm_quotes_falls_back_when_not_required():
    summaries = ["读者询问如何在线续借一本书"]

    result = mod._validate_llm_quotes(["想知道能否延长借期"], summaries, required=False)

    assert result == ["读者询问如何在线续借一本书"]


def test_restore_locked_row_fields_keeps_structure_but_allows_text():
    rows = [
        {
            "category": "借阅异常-预约图书缺失",
            "description": "old",
            "cumulative_count": 10,
            "current_count": 3,
            "growth_pct": 50.0,
            "growth_text": "上涨50.0%",
            "share_pct": 12.3,
            "quotes": ["old quote"],
            "row_type": "target",
        }
    ]
    snapshot = mod._row_lock_snapshot(rows)

    rows[0].update(
        {
            "category": "被LLM改坏",
            "cumulative_count": 999,
            "current_count": 999,
            "growth_text": "被LLM改坏",
            "description": "new",
            "quotes": ["new quote"],
        }
    )
    mod._restore_locked_row_fields(rows, snapshot)

    assert rows[0]["category"] == "借阅异常-预约图书缺失"
    assert rows[0]["current_count"] == 3
    assert rows[0]["cumulative_count"] == 10
    assert rows[0]["growth_text"] == "上涨50.0%"
    assert rows[0]["description"] == "new"
    assert rows[0]["quotes"] == ["new quote"]


def test_validate_overall_text_requires_core_numbers_and_top_item():
    stats = {
        "daily_total": 470,
        "reference_count": 406,
        "target_count": 62,
        "top_focus_rows": [{"category_display": "自助续借流程"}],
        "top_target_rows": [{"category_display": "预约图书缺失"}],
    }

    assert mod._validate_overall_text(
        "2026年6月7日共470件，常规类406条，异常类62条，重点为自助续借流程。", stats
    )
    assert not mod._validate_overall_text(
        "2026年6月7日共470件，常规类406条，重点为自助续借流程。", stats
    )
    assert not mod._validate_overall_text(
        "2026年6月7日共470件，常规类406条，异常类62条，重点为其他事项。", stats
    )


def test_strip_html_tags_removes_llm_html():
    assert mod._strip_html_tags("<script>x</script>预约<span>指南</span>") == "x预约指南"


def test_normalize_requires_llm_and_locks_structural_fields(monkeypatch):
    class FakeClient:
        is_available = True

        def __init__(self, settings):
            pass

        def chat(self, prompt):
            if "整体情况" in prompt:
                return "2026年6月7日当日共2件，常规类1条，异常类1条，重点围绕线上服务-自助续借流程和借阅异常-预约图书缺失。"
            if "预约图书缺失" in prompt:
                return '[{"label":"被篡改","description":"<b>LLM总结读者反映图书未在架上。</b>","quotes":["找不到预约图书"]}]'
            return '[{"label":"被篡改","description":"<b>LLM总结读者集中询问续借规则。</b>","quotes":["如何在线续借"]}]'

    monkeypatch.setattr(mod, "get_settings", lambda: object(), raising=False)
    monkeypatch.setattr("terminator.llm_client.OpenAICompatibleClient", FakeClient)

    params = {
        "date_field": "event_time",
        "label_field": "topic",
        "category_field": "kind",
        "reference_value": "常规",
        "target_value": "异常",
        "summary_field": "summary",
        "start_date": "2026-06-07",
        "end_date": "2026-06-08",
        "target_top_n": 1,
        "focus_top_n": 1,
        "focus_selection_mode": "top_n",
        "force_all_records_current": False,
        "first_report_no_history": False,
        "llm_enrich": True,
        "overall_llm_enrich": True,
        "row_llm_required": True,
        "overall_llm_required": True,
        "llm_quote_min_count": 1,
    }
    definition = MetricDefinition(
        id="daily_two_chapter_summary", module="daily_two_chapter_summary", params=params
    )
    response = {
        "hits": {
            "hits": [
                {
                    "_source": {
                        "event_time": "2026-06-07T10:00:00",
                        "topic": "线上服务-自助续借流程",
                        "kind": "常规",
                        "summary": "读者询问如何在线续借一本书",
                    }
                },
                {
                    "_source": {
                        "event_time": "2026-06-07T11:00:00",
                        "topic": "借阅异常-预约图书缺失",
                        "kind": "异常",
                        "summary": "读者表示架上找不到预约图书",
                    }
                },
            ]
        }
    }

    result = mod.Module().normalize(definition, response, {})

    assert result["llm_status"]["overall_applied"] is True
    assert result["llm_status"]["rows_applied_count"] == 2
    focus = result["focus_rows"][0]
    target = result["target_rows"][0]
    assert focus["category"] == "线上服务-自助续借流程"
    assert target["category"] == "借阅异常-预约图书缺失"
    assert focus["current_count"] == 1
    assert target["current_count"] == 1
    assert "<b>" not in focus["description"]
    assert "<b>" not in target["description"]
    assert focus["quotes"] == ["读者询问如何在线续借一本书"]
    assert target["quotes"] == ["读者表示架上找不到预约图书"]
    assert "当日共2件" in result["overall_text"]


def test_build_rows_computes_share_of_type_pct_separately():
    from collections import Counter

    params = {"table_show_warning_prefix": False}
    current_counts = Counter({"A": 10, "B": 5})
    previous_counts = Counter({"A": 8})
    cumulative_counts = Counter({"A": 20, "B": 8})
    current = [{"label": "A", "summary": "s"}, {"label": "B", "summary": "s"}]

    rows = mod._build_rows(
        ["A"],
        current,
        current_counts,
        previous_counts,
        cumulative_counts,
        total=100,
        params=params,
        max_rows=1,
        row_type="target",
        type_total=15,
    )
    assert rows[0]["share_pct"] == 10.0
    assert rows[0]["share_of_type_pct"] == 66.7

    rows = mod._build_rows(
        ["A"],
        current,
        current_counts,
        previous_counts,
        cumulative_counts,
        total=100,
        params=params,
        max_rows=1,
        row_type="focus",
        type_total=50,
    )
    assert rows[0]["share_pct"] == 10.0
    assert rows[0]["share_of_type_pct"] == 20.0


def test_label_replacements_are_profile_specific():
    text = "该问题比较集中"
    assert mod._sanitize_banned_words(text) == text
    assert mod._sanitize_banned_words(text, {"word_replacements": {"问题": "事项"}}) == "该事项比较集中"


def test_skip_llm_covers_quotes_rows_and_overall(monkeypatch):
    def forbid_call(*args, **kwargs):
        raise AssertionError("unexpected inference")

    monkeypatch.setattr(mod, "_llm_select_quotes", forbid_call)
    monkeypatch.setattr(mod, "_enrich_rows_with_llm", forbid_call)
    monkeypatch.setattr(mod, "_enrich_overall_with_llm", forbid_call)
    hits = [{"_source": {
        "timestamp": "2025-03-01", "label": "展品入馆", "category": "新增", "summary": f"展品{i}",
    }} for i in range(4)]
    definition = MetricDefinition(id="daily", module=mod.Module.module, params={
        "quote_llm": True, "llm_enrich": True, "overall_llm_enrich": True, "quote_limit": 2,
        "target_value": "新增", "reference_value": "轮换", "overall_template": "本期入馆{target_count}件",
    })
    result = mod.Module().normalize(definition, {"hits": {"hits": hits}}, {"skip_llm": True})
    assert result["overall_text"] == "本期入馆4件"
    assert result["target_rows"][0]["quotes"] == ["展品0", "展品1"]
    assert not result["llm_status"]["overall_attempted"]
