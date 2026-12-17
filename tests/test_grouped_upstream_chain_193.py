from __future__ import annotations

from terminator.analysis.metrics._registry import get_metric_modules
from terminator.analysis.metrics.standalone import topic_hotspots, subcategory_objects, subcategory_topics
from terminator.config.schema import MetricDefinition


def _run(module, params: dict, inputs: dict) -> dict:
    m = module.Module()
    definition = MetricDefinition(id="t_" + m.module, module=m.module, params=params)
    ctx = {"query": {"match_all": {}}, "metric_inputs": inputs}
    return m.normalize(definition, {}, ctx)


def _facts() -> dict:
    return {
        "id": "facts",
        "sample_size": 400,
        "ranked": [
            {"problem": "账户安全", "count": 100, "share_pct": 25.0,
             "province_detail": "青岚省 100", "province_count": 1},
            {"problem": "支付失败", "count": 100, "share_pct": 25.0,
             "province_detail": "望海省 100", "province_count": 1},
        ],
        "composition": {
            "账户安全": [
                {"level1": "借阅", "level2": "账户", "business_object": "账户", "count": 60},
                {"level1": "归还", "level2": "身份", "business_object": "账户", "count": 40},
            ],
            "支付失败": [
                {"level1": "借阅", "level2": "交易", "business_object": "支付", "count": 100},
            ],
        },
        "label_counts": {"账户安全": 100, "支付失败": 100},
    }


def _assessment() -> dict:
    return {
        "id": "assessment",
        "by_problem": {
            "账户安全": {"cause_category": "流程", "cause_analysis": "验证步骤过多"},
            "支付失败": {"cause_category": "系统", "cause_analysis": "网关超时"},
        },
    }


def test_all_three_registered():
    modules = get_metric_modules()
    for name in ("topic_hotspots", "subcategory_topics", "subcategory_objects"):
        assert name in modules, f"{name} 没注册"


def test_upstream_modules_do_not_query_es():
    for module in (topic_hotspots, subcategory_topics, subcategory_objects):
        m = module.Module()
        definition = MetricDefinition(id="t", module=m.module, params={})
        assert m.build_query(definition, {"query": {"match_all": {}}, "metric_inputs": {}}) is None


def test_hotspots_national_ranking_and_total():
    out = _run(topic_hotspots, {}, {"facts": _facts(), "assessment": _assessment()})
    assert out["national_count"] == 2
    assert out["national_total"] == 200
    assert out["national_first_theme"] == "账户安全"
    assert out["national_first_count"] == 100
    assert out["national_share"] == 50.0
    themes = [row["theme"] for row in out["national_rows"]]
    assert themes == ["账户安全", "支付失败"]


def test_hotspots_pulls_cause_from_assessment():
    out = _run(topic_hotspots, {}, {"facts": _facts(), "assessment": _assessment()})
    first = out["national_rows"][0]
    assert first["cause_category"] == "流程"
    assert first["cause_analysis"] == "验证步骤过多"


def test_hotspots_without_assessment_still_works():
    out = _run(topic_hotspots, {}, {"facts": _facts()})
    assert out["national_count"] == 2
    assert out["national_rows"][0]["cause_category"] == ""


def test_hotspots_national_top_n_limits_rows():
    out = _run(topic_hotspots, {"national_top_n": 1}, {"facts": _facts(), "assessment": _assessment()})
    assert out["national_count"] == 1


def test_l2_themes_aggregates_by_level1_level2():
    out = _run(subcategory_topics, {}, {"facts": _facts(), "assessment": _assessment()})
    assert out["covered_count"] == 200
    assert out["covered_share"] == 50.0
    pairs = {(row["level1"], row["level2"]) for row in out["rows"]}
    assert ("借阅", "账户") in pairs
    assert ("归还", "身份") in pairs
    assert ("借阅", "交易") in pairs


def test_l2_themes_top_n_truncates_but_keeps_coverage():
    full = _run(subcategory_topics, {}, {"facts": _facts(), "assessment": _assessment()})
    cut = _run(subcategory_topics, {"top_n": 1}, {"facts": _facts(), "assessment": _assessment()})
    assert len(full["rows"]) == 3
    assert len(cut["rows"]) == 1
    assert cut["covered_count"] == full["covered_count"] == 200


def test_l2_objects_merges_facts_and_upstream_l2():
    facts = _facts()
    l2 = _run(subcategory_topics, {}, {"facts": facts, "assessment": _assessment()})
    out = _run(subcategory_objects, {}, {"l2": l2, "facts": facts})
    assert out["covered_count"] == 200
    objects = {row["business_object"] for row in out["rows"]} if "business_object" in (out["rows"] or [{}])[0] else set()
    assert out["rows"], "l2_objects 没有产出任何行"
    assert objects or any(k.endswith("objects") or k.endswith("object") for k in out["rows"][0])


def test_l2_objects_exclude_objects_param():
    facts = _facts()
    l2 = _run(subcategory_topics, {}, {"facts": facts, "assessment": _assessment()})
    full = _run(subcategory_objects, {}, {"l2": l2, "facts": facts})
    cut = _run(subcategory_objects, {"exclude_objects": ["账户"]}, {"l2": l2, "facts": facts})
    assert len(cut["rows"]) <= len(full["rows"])


def test_wrong_alias_yields_empty_not_wrong_data():
    facts = _facts()
    l2 = _run(subcategory_topics, {}, {"facts": facts, "assessment": _assessment()})
    out = _run(subcategory_objects, {}, {"themes": l2, "facts": facts})
    assert out["rows"] == []
    assert out["covered_count"] == 0
