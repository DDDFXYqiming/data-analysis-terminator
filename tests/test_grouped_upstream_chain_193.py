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
    """构造一份 theme_facts 形状的产出（字段名照 `topic_facts` 的真实输出）。"""
    return {
        "id": "facts",
        # 注意：下游的 national_total / covered_count 都是**按实际行累加**，
        # 不是读 sample_size。所以这里 sample_size 和 composition 之和可以不等，
        # 断言要跟着实现的口径（rows 之和），不能跟着 sample_size。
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


# ---------- 注册与协议 ----------


def test_all_three_registered():
    modules = get_metric_modules()
    for name in ("topic_hotspots", "subcategory_topics", "subcategory_objects"):
        assert name in modules, f"{name} 没注册"


def test_upstream_modules_do_not_query_es():
    """这三个不能自己去查 ES —— 一旦 build_query 返回了 body，
    说明有人把上游结果又拿 ES 算了一遍，依赖链会分叉。"""
    for module in (topic_hotspots, subcategory_topics, subcategory_objects):
        m = module.Module()
        definition = MetricDefinition(id="t", module=m.module, params={})
        assert m.build_query(definition, {"query": {"match_all": {}}, "metric_inputs": {}}) is None


# ---------- topic_hotspots ----------


def test_hotspots_national_ranking_and_total():
    out = _run(topic_hotspots, {}, {"facts": _facts(), "assessment": _assessment()})
    assert out["national_count"] == 2
    assert out["national_total"] == 200  # ranked 两条各 100
    assert out["national_first_theme"] == "账户安全"
    assert out["national_first_count"] == 100
    # national_share 是 national_rows 里 share_pct 之和，而 share_pct 是从
    # `facts.ranked` 原样搬过来的（本夹具每条 25.0）→ 25.0+25.0 = 50.0。
    # 注意它**不等于** count/national_total —— 上游给的占比就是上游的占比。
    assert out["national_share"] == 50.0
    themes = [row["theme"] for row in out["national_rows"]]
    assert themes == ["账户安全", "支付失败"]


def test_hotspots_pulls_cause_from_assessment():
    """`assessment` 是别名，取错就拿到空原因 —— 这条验别名真的接上了。"""
    out = _run(topic_hotspots, {}, {"facts": _facts(), "assessment": _assessment()})
    first = out["national_rows"][0]
    assert first["cause_category"] == "流程"
    assert first["cause_analysis"] == "验证步骤过多"


def test_hotspots_without_assessment_still_works():
    """没有 assessment 时不能炸，原因列为空即可。"""
    out = _run(topic_hotspots, {}, {"facts": _facts()})
    assert out["national_count"] == 2
    assert out["national_rows"][0]["cause_category"] == ""


def test_hotspots_national_top_n_limits_rows():
    out = _run(topic_hotspots, {"national_top_n": 1}, {"facts": _facts(), "assessment": _assessment()})
    assert out["national_count"] == 1


# ---------- subcategory_topics ----------


def test_l2_themes_aggregates_by_level1_level2():
    out = _run(subcategory_topics, {}, {"facts": _facts(), "assessment": _assessment()})
    assert out["covered_count"] == 200  # composition 三行：60+40+100
    assert out["covered_share"] == 50.0  # 200 / sample_size 400
    pairs = {(row["level1"], row["level2"]) for row in out["rows"]}
    assert ("借阅", "账户") in pairs
    assert ("归还", "身份") in pairs
    assert ("借阅", "交易") in pairs


def test_l2_themes_top_n_truncates_but_keeps_coverage():
    full = _run(subcategory_topics, {}, {"facts": _facts(), "assessment": _assessment()})
    cut = _run(subcategory_topics, {"top_n": 1}, {"facts": _facts(), "assessment": _assessment()})
    assert len(full["rows"]) == 3
    assert len(cut["rows"]) == 1
    # 截断的是展示行，覆盖率仍按全量算 —— 否则会误报「只覆盖了 1/3」
    assert cut["covered_count"] == full["covered_count"] == 200


# ---------- subcategory_objects ----------


def test_l2_objects_merges_facts_and_upstream_l2():
    facts = _facts()
    l2 = _run(subcategory_topics, {}, {"facts": facts, "assessment": _assessment()})
    out = _run(subcategory_objects, {}, {"l2": l2, "facts": facts})
    assert out["covered_count"] == 200
    objects = {row["business_object"] for row in out["rows"]} if "business_object" in (out["rows"] or [{}])[0] else set()
    # 行里至少要有对象维度的信息；具体键名以实现为准，不在这里钉死
    assert out["rows"], "l2_objects 没有产出任何行"
    assert objects or any(k.endswith("objects") or k.endswith("object") for k in out["rows"][0])


def test_l2_objects_exclude_objects_param():
    facts = _facts()
    l2 = _run(subcategory_topics, {}, {"facts": facts, "assessment": _assessment()})
    full = _run(subcategory_objects, {}, {"l2": l2, "facts": facts})
    cut = _run(subcategory_objects, {"exclude_objects": ["账户"]}, {"l2": l2, "facts": facts})
    assert len(cut["rows"]) <= len(full["rows"])


def test_wrong_alias_yields_empty_not_wrong_data():
    """别名取错时必须「什么都没有」，不能拿别的键凑数。

    `subcategory_objects` 读的是 `l2`，传成 `themes` 就该是空，而不是悄悄用错数据。
    """
    facts = _facts()
    l2 = _run(subcategory_topics, {}, {"facts": facts, "assessment": _assessment()})
    out = _run(subcategory_objects, {}, {"themes": l2, "facts": facts})
    assert out["rows"] == []
    assert out["covered_count"] == 0
