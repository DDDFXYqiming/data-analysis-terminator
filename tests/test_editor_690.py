import json

import pytest

from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.chapter_summary import Module as Summary
from terminator.analysis.metrics.standalone.topic_coverage import Module as Coverage
from terminator.api.metric_edit import chapter_summary_params
from terminator.config.schema import MetricDefinition
from terminator.render.table_section import _render_text, _stats, _catalog, _format
from terminator.render.xlsx_ledger import preview_sheet


def facts():
    return {"sample_size": 10000, "ranked": [{"count": count} for count in [329]*10 + [328]*5 + [300]*7 + [197]],
            "label_counts": {"信息不足": 900, "新主题待归并": 1300, "": 573},
            "fallback_labels": ["信息不足", "新主题待归并"], "emerging": []}


def coverage(top=15):
    return Coverage().normalize(MetricDefinition(id="theme_coverage", module="topic_coverage",
                                                  params={"display_top_n": top}), {}, {"metric_inputs": {"facts": facts()}})


def test_label_rows_use_the_full_denominator_and_keep_legacy_top_n():
    result = coverage()
    assert result["covered_count"] == 4930 == result["display_covered_count"]
    assert result["top_coverage"][0]["share_pct"] == 49.30
    assert result["label_coverage"]["matched_count"] == 7227
    assert result["label_coverage"]["matched_pct"] == 72.27
    rows = result["label_coverage"]["rows"]
    assert [(r["name"], r["count"], r["share_pct"]) for r in rows] == [
        ("已命中", 7227, 72.27), ("信息不足", 900, 9.0), ("新主题待归并", 1300, 13.0), ("空", 573, 5.73)]
    assert coverage(2)["label_coverage"] == result["label_coverage"]
    assert "label_coverage.rows" in describe("topic_coverage")["rowSets"]
    header, out = preview_sheet(result, {"rows": "label_coverage.rows", "columns": [{"key":"name"},{"key":"count"},{"key":"share_pct"}]})
    assert header == ["name","count","share_pct"] and out[0] == ["已命中",7227,72.27]
    empty = {"sample_size": 0, "ranked": [], "label_counts": {}, "fallback_labels": [], "emerging": []}
    assert Coverage().normalize(MetricDefinition(id="x", module="topic_coverage"), {},
                                {"metric_inputs": {"facts": empty}})["label_coverage"]["rows"][0]["share_pct"] is None


def test_summary_uses_current_period_selected_nested_fields_and_display_policy(monkeypatch):
    def prompt(self, template, payload, max_chars):
        assert payload["实际统计账期"] == "2026年9-11月"
        assert "实际统计账期" in template and "小数" in template
        assert value in str(payload)
        assert not leak or leak not in str(payload)
        # A deterministic deliberately wrong model response must not make TOP N the label rate.
        return "本期主题覆盖率为49.3%，耗时11.1小时，有27.7127万单。上月主题覆盖率为49.3%。"
    monkeypatch.setattr(Summary,"_llm",prompt)
    context={"metric_inputs":{"覆盖":coverage(), "账期":{"points":[
        {"key":"2026-09"},{"key":"2026-10"},{"key":"2026-11"}]}}}
    value="72.27"; leak="2,930"  # Not part of the selected known facts.
    definition=MetricDefinition(id="chapter_test", module="chapter_summary", inputs={"覆盖":"theme_coverage","账期":"months"},
      params={"prompt":"以本期数据为依据。", "pick":{"覆盖":["covered_count","label_coverage.matched_pct"]},
              "narrative_digits":2,"min_numbers":1})
    out=Summary().normalize(definition,{},context)
    assert "本期主题覆盖率为72.27%" in out["text"] and "上月主题覆盖率为49.30%" in out["text"]
    assert "11.10小时" in out["text"] and "27.71万单" in out["text"]
    assert "真实标签命中数量" not in str(out["payload"])
    value="4,930"; leak="72.27"
    fallback=MetricDefinition(id="chapter_test",module="chapter_summary", inputs=definition.inputs,
        params={**definition.params,"pick":{"覆盖":["covered_count"]}})
    out=Summary().normalize(fallback,{},context)
    assert "前 N 个主题合计占比为49.30%" in out["text"] and "72.27" not in str(out["payload"])


def test_summary_does_not_rewrite_the_same_percentage_in_another_scope(monkeypatch):
    answer = "本期主题覆盖率为49.3%。"
    monkeypatch.setattr(Summary, "_llm", lambda *_: answer)
    overall = coverage()
    branch = {"covered_count": 3000, "label_coverage": {"sample_size": 10000, "matched_count": 4930, "matched_pct": 49.30}}
    params = {"prompt": "使用已选字段", "narrative_digits": 2, "min_numbers": 1,
              "pick": {"总体": ["top_coverage", "label_coverage.matched_pct"],
                       "区域": ["label_coverage.matched_pct"]}}
    definition = MetricDefinition(id="qa", module="chapter_summary", inputs={"总体":"whole", "区域":"branch"}, params=params)
    got = Summary().normalize(definition, {}, {"metric_inputs": {"总体": overall, "区域": branch}})
    assert got["text"] == "本期主题覆盖率为49.30%。"
    assert "真实标签命中数量" not in str(got["payload"])
    assert "72.27%" in str(got["payload"]) and "49.30%" in str(got["payload"])
    single = MetricDefinition(id="qa", module="chapter_summary", inputs={"总体":"whole"}, params=params)
    answer = "华北分组中，本期主题覆盖率为49.3%。本期标签命中率为49.3%（子样本）。"
    got = Summary().normalize(single, {}, {"metric_inputs": {"总体": overall}})
    assert got["text"] == "华北分组中，本期主题覆盖率为49.30%。本期标签命中率为49.30%（子样本）。"
    answer = "本期总体主题覆盖率为49.3%。"
    got = Summary().normalize(single, {}, {"metric_inputs": {"总体": overall}})
    assert got["text"] == "本期总体主题覆盖率为72.27%。"
    for example in (
        "2026年9月主题覆盖率为49.30%，11月主题覆盖率为72.27%",
        "主题覆盖率为49.30%（9月）",
        "分省主题覆盖率为49.30%",
        "本期主题覆盖率为49.30%（9月）",
    ):
        answer = example
        assert Summary().normalize(single, {}, {"metric_inputs": {"总体": overall}})["text"] == example



def test_save_uses_a_validated_field_map_without_rewriting_old_parameters():
    chosen={"覆盖":["label_coverage.matched_count","label_coverage.matched_pct"]}
    result=chapter_summary_params({"prompt":"使用真实数据","narrative_digits":2,"pick":json.dumps(chosen)},
                                 {"覆盖":"theme_coverage"})
    assert result["pick"] == chosen
    with pytest.raises(ValueError):
        chapter_summary_params({"pick":json.dumps({"不在上游":["x"]})},{"覆盖":"theme_coverage"})


def test_catalog_and_stats_preserve_business_text_and_actual_numbers():
    rules={"categories":{"duration":{"digits":2},"integer":{"digits":2}}}
    stats=_stats({"stats":{"count":4,"avg":11.1, "max":10568.36},"percentiles":{"50.0":0.2,"95.0":58.2}},
                 {"metric":"latency","type":"stats"},display=rules)
    assert "| 平均值 | 11.10 |" in stats and "| 中位数(P50) | 0.20 |" in stats
    assert "| 最大值 | 10,568.36 |" in stats
    assert "381.45万" in _render_text("{total:wan2}",{"total":3814524})
    assert "381.45万" in _render_text("{total:wan}",{"total":3814524},display=rules)
    assert "381.5万" in _render_text("{total:wan}",{"total":3814524})
    catalog=_catalog({"type":"catalog","items":[{"name":"月度异动","formula":"按三个自然月","note":"新版"},
        {"name":"旧条目","desc":"旧界面保存的说明"}]}, {})
    assert "| 月度异动 | 按三个自然月 | — | 新版 |" in catalog
    assert "| 旧条目 |  | — | 旧界面保存的说明 |" in catalog
    assert _format(72.27, "percent2") == "72.27%"
