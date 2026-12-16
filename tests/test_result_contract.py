from unittest.mock import Mock

import pytest

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.metrics.standalone.result_projection import project
from terminator.api.metric_plan import validate_metric_plan
from terminator.api.modules import module_schema


def test_row_schema_without_samples():
    def shape(name):
        return module_schema(name)["result_schema"]

    assert shape("count_total")["scalars"]["total"]["type"] == "integer"
    assert shape("terms_distribution")["rowSets"]["items"]["share_pct"]["unit"] == "%"
    assert shape("date_histogram")["rowSets"]["points"]["key"]["group"]
    assert shape("filters")["status"] == "dynamic"
    assert shape("topic_coverage")["requires"]["facts"]["paths"][1] == "ranked[].count"


def test_bad_inputs_before_query():
    es = Mock()
    total = dict(id="total", module="count_total")
    for inputs in ({}, {"facts": "total"}):
        defs = [total, dict(id="coverage", module="topic_coverage", inputs=inputs)]
        assert not validate_metric_plan(defs)["ok"]
        with pytest.raises(ValueError, match="coverage.*inputs.facts" + (".*total.*ranked" if inputs else "")):
            execute_metrics(es, ("coverage",), defs, {})
    with pytest.raises(ValueError, match="cycle"):
        execute_metrics(es, ("a",), [dict(id=a, module="result_projection", inputs={"source": b})
                                    for a, b in [("a", "b"), ("b", "a")]], {})
    assert not es.mock_calls


def test_projection_reuses_one_source():
    es = Mock()
    es.msearch.return_value = {"responses": [{"hits": {"total": {"value": 3}}, "aggregations": {
        "terms": {"buckets": [{"key": "甲", "doc_count": 3}, {"key": "乙", "doc_count": 0}]}}}]}
    source = dict(id="terms", module="terms_distribution", field="category")
    binding = dict(module="result_projection", inputs={"source": "terms"},
                   row_set="items", key_column="key", value_column="count")
    output = dict(binding, id="named", key_name="渠道", value_name="单量")
    result = execute_metrics(es, ("named", "original"), [source, output, dict(binding, id="original")], {})
    assert result["named"]["rows"] == [{"渠道": "甲", "单量": 3}, {"渠道": "乙", "单量": 0}]
    assert result["original"]["rows"][1] == {"key": "乙", "value": 0}
    assert result["terms"]["items"][0]["count"] == 3
    es.msearch.assert_called_once()
    assert len(es.msearch.call_args.kwargs["searches"]) == 2
    for replacement, text in [({"key_name": "单量"}, "value_name"), ({"value_column": "bad"}, "items[].bad")]:
        check = validate_metric_plan([source, {**output, **replacement}])
        assert any(text in f["hint"] for f in check["findings"])
    empty = project({"items": []}, "items", "key", "count", "渠道", "单量")
    assert empty["rows"] == [] and empty["columns"] == ["渠道", "单量"]


def test_catalog_and_operations_share_requirements():
    from terminator.analysis.portable import AnalysisSpec

    rules = next(p["rules"] for p in module_schema("aggregate")["params"] if p["key"] == "measures")
    assert rules["operations"]["count"]["field"] == "optional"
    avg = rules["operations"]["avg"]
    assert avg["field"] == "required" and "string" not in avg["fieldTypes"]
    assert rules["where"]["is_null"] == "forbidden" and rules["where"]["eq"] == "scalar"
    for value in (0, False):
        spec = AnalysisSpec.model_validate({"measures": [
            dict(key="n", op="count", where=[dict(field="flag", op="eq", value=value)]),
            dict(key="v", op="avg", field="amount"),
        ]})
        assert spec.measures[0].where[0].value is value
        assert spec.measures[1].precision == avg["defaultPrecision"]
    with pytest.raises(ValueError, match="field"):
        AnalysisSpec.model_validate({"measures": [dict(key="v", op="avg")]})
    with pytest.raises(ValueError, match="where"):
        AnalysisSpec.model_validate({"measures": [dict(key="n", op="count", where=[])]})
    with pytest.raises(ValueError, match="measures.*field"):
        spec.check_fields({"amount": "string", "flag": "boolean"})
