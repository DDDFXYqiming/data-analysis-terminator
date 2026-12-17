from decimal import Decimal

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.contributions import coverage, directional
from terminator.analysis.portable.runtime import local_support
from terminator.api.metric_plan import validate_metric_plan
from terminator.api.modules import module_schema
from terminator.config.schema import MetricDefinition


def test_directional_uses_both_denominators_and_keeps_other_groups():
    rows = [dict(group="甲",before=10,after=25),dict(group="乙",before=10,after=5),
            dict(group="丙",before=0,after=5,state="added"),dict(group="丁",before=5,after=0,state="removed")]
    m = directional({"rows":rows},1)
    assert (m["before_total"],m["after_total"],m["increase"],m["decrease"],m["delta_total"])==(25,35,20,10,10)
    assert (m["remainder_increase"],m["remainder_decrease"],m["remainder_net"])==(5,10,-5)
    assert m["rows"][0]["increase_pct"]==75
    assert m["rows"][1]["state"]=="remainder"
    rows[0]["after"]=15
    m = directional({"rows":rows})
    assert m["delta_total"]==0
    groups={r["group"]:r for r in m["rows"]}
    assert groups["乙"]["decrease_pct"]==groups["丁"]["decrease_pct"]==50
    assert groups["丁"]["state"]=="removed" and groups["丙"]["state"]=="added"
    assert directional({"rows":rows[:1],"rows_omitted":3})["status"]=="incomplete"


def test_coverage_computes_before_capping_and_supports_ties():
    inputs={"items":[dict(key=k,count=v) for k,v in zip("甲乙丙丁",[50,30,15,5])]}
    t=coverage(inputs,Decimal(80),"first")
    assert [r["cumulative_pct"] for r in t["rows"]]==[50,80,95,100]
    assert [r["key"] for r in t["rows"] if r["selected"]]==["甲","乙"]
    assert coverage(inputs,Decimal(81),"first")["first_at"]==3
    inputs["items"][1]["count"]=20
    inputs["items"][2]["count"]=20
    inputs["items"][3]["count"]=10
    t=coverage(inputs,Decimal(70),"include_ties",2)
    assert len(t["rows"])==2
    assert t["first_at"]==2 and t["target_group_count"]==3 and t["covered_pct"]==90
    assert t["total_weight"]==100 and t["rows_omitted"]==2
    assert coverage(inputs,Decimal(0),"first")["target_group_count"]==0


def test_coverage_merge_by_key_precise_comparison_and_bad_inputs():
    rows=[dict(key="甲",count=.1),dict(key="甲",count=.2),dict(key="乙",count=.7)]
    t=coverage({"rows":rows},Decimal(70),"first")
    assert t["first_at"]==1 and t["covered_pct"]==70 and t["total_weight"]==1
    r=coverage({"rows":rows[1:],"complete":False},Decimal(60),"first")
    assert r["status"]=="incomplete" and not r["rows"]
    r=coverage({"rows":[dict(category="甲",weight=5,negative_count=1)]},Decimal(80),"first")
    assert r["status"]=="negative_weight" and r["negative_count"]==1
    r=coverage({"rows":[dict(key="甲",count=0)]},Decimal(80),"first")
    assert r["status"]=="zero_total" and r["rows"][0]["cumulative_pct"] is None


@pytest.mark.parametrize(("module","params"),[
    ("directional_contribution",{"group_field":"name","before_field":"old_amt","after_field":"new_amt"}),
    ("cumulative_contribution",{"category_field":"name","weight_field":"new_amt"}),
])
def test_catalog_supports_duckdb_and_source_values(module,params):
    schema=module_schema(module)
    assert schema["execution"]=="portable" and "rows" in schema["output_fields"]
    assert all(p["fieldType"] in ("numeric","not_datetime") for p in schema["params"] if p["key"].endswith("_field"))
    src=metric_module(module)
    local_support(module,{},src)
    spec=src.build_analysis(MetricDefinition("test_",module,params=params))
    assert spec.limit is None
    assert validate_metric_plan([dict(id="test_",module=module,**params)],{"name","old_amt","new_amt"},
                               {"name":"keyword","old_amt":"float","new_amt":"float"})["ok"]
    assert src.build_analysis(MetricDefinition("test_",module,inputs={"source":"existing"})) is None


def test_threshold_compares_unrounded_engine_output():
    from terminator.analysis.portable.query import Query, finish

    module=metric_module("cumulative_contribution")
    definition=MetricDefinition("test_","cumulative_contribution",params={"category_field":"name","weight_field":"amount","coverage_pct":70})
    spec=module.build_analysis(definition)
    types={"name":"keyword","amount":"float"}
    query=Query(spec,types,(),"UTC",preserve_measure_values=True)
    source=[dict(category="甲",weight=Decimal("0.699999999999"),negative_count=0,missing_count=0),
            dict(category="乙",weight=Decimal("0.300000000001"),negative_count=0,missing_count=0)]
    engine=finish(query,"test_",source,2,"duckdb")
    assert next(r["weight"] for r in engine["items"] if r["category"]=="甲")==Decimal("0.699999999999")
    result=module.normalize(definition,engine,{})
    assert result["first_at"]==2 and result["covered_pct"]==100
