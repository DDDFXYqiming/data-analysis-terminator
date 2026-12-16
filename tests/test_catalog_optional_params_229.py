from terminator.analysis.metrics import metric_module
from terminator.api.modules import module_schema
from terminator.config.schema import MetricDefinition


def params_for(name):
    return {p["key"]: p for p in module_schema(name)["params"]}


def query(name, **params):
    return metric_module(name).build_query(MetricDefinition("metric", name, params=params), {})


def test_structure_omissions_are_explicit_and_have_real_query_defaults():
    for module, key in [
        ("terms_distribution", "base_filter"),
        ("monthly_comparison", "breakdowns"),
        ("duration_percentiles", "percents"),
        ("date_histogram_nested", "sub_agg"),
        ("date_histogram_nested", "sub_agg_name"),
    ]:
        item = params_for(module)[key]
        assert not item["required"] and item["formOmit"]
    monthly = query("monthly_comparison", field="posted_at")["aggs"]["metric"]
    assert monthly["date_histogram"] == {"field": "posted_at", "calendar_interval": "month", "format": "yyyy-MM"}
    assert monthly["aggs"] == {}
    duration = query("duration_percentiles", field="minutes")["aggs"]
    assert duration["metric_percentiles"]["percentiles"] == {"field": "minutes", "percents": [50, 95]}
    nested = query("date_histogram_nested", field="posted_at")["aggs"]["metric"]
    assert nested["date_histogram"]["calendar_interval"] == "day"
    assert nested["aggs"] == {}
    assert params_for("date_histogram_nested")["sub_agg"]["formOmitChangesShape"] is True


def test_limited_filter_form_matches_existing_runtime_modes():
    schema = params_for("filter_count")
    assert schema["operator"]["formOptions"] == ["missing", "exists"]
    assert schema["operator"]["options"] == ["missing", "exists", "term", "range"]
    assert query("filter_count", field="amount")["aggs"]["metric"]["filter"] == {
        "bool": {"must_not": {"exists": {"field": "amount"}}},
    }
    assert query("filter_count", field="amount", operator="exists")["aggs"]["metric"]["filter"] == {
        "exists": {"field": "amount"}
    }


def test_old_structures_are_preserved_and_unknown_ones_are_not_assumed_optional():
    filters = {"term": {"country": "库区甲"}}
    assert query("terms_distribution", field="category", base_filter=filters)["query"] != {"match_all": {}}
    monthly = query("monthly_comparison", field="posted_at", breakdowns={"by_store": {"field": "store"}})
    assert monthly["aggs"]["metric"]["aggs"]["by_store"]["terms"]["field"] == "store"
    custom = query("duration_percentiles", field="minutes", percents=[10, 90])
    assert custom["aggs"]["metric_percentiles"]["percentiles"]["percents"] == [10, 90]
    assert query("filter_count", field="amount", operator="range", range={"gte": 2})["aggs"]["metric"]["filter"] == {
        "range": {"amount": {"gte": 2}}
    }
    for module in ("action_plan", "cohort_retention"):
        assert not any(p.get("formOmit") for p in module_schema(module)["params"])



def test_duration_field_plan_and_form_share_numeric_contract():
    from terminator.api.metric_plan import validate_metric_plan

    assert params_for("duration_percentiles")["field"]["fieldType"] == "numeric"
    metric = [{"id": "metric", "module": "duration_percentiles", "field": "elapsed"}]
    for field_type in ("number", "integer", "long", "scaled_float"):
        assert validate_metric_plan(metric, {"elapsed"}, {"elapsed": field_type})["ok"]
    result = validate_metric_plan(metric, {"elapsed"}, {"elapsed": "keyword"})
    assert not result["ok"]
    assert any("要数值列" in finding["hint"] for finding in result["findings"])
