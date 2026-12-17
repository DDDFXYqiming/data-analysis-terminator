import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.paired_analysis import rank_result, monthly_targets
from terminator.api.metric_plan import validate_metric_plan
from terminator.api.modules import module_schema
from terminator.config.schema import MetricDefinition


def pair(x,y,n=1,g=None):
    return dict(x=x,y=y,count=n,group=g)


def test_average_ranks_use_same_observations_and_frequency_weights():
    x=rank_result({"items":[pair(1,9,g="甲"),pair(2,4,g="甲"),pair(3,1,g="甲"),pair(None,8,g="甲")]},
                  "X × Y",True)
    assert x["method"]=="spearman" and x["r"]==-1
    assert x["rows"][1]["group"]=="甲" and x["rows"][1]["excluded"]==1
    grouped=rank_result({"items":[pair(1,1,2,"甲"),pair(2,3,1,"甲"),pair(7,7,1,"乙"),pair(9,9,1,"乙")]},
                        "X × Y",True)
    groups={r["group"]:r for r in grouped["rows"][1:]}
    a,b=groups["甲"],groups["乙"]
    assert a["valid"]==3 and a["r"]==1 and (a["tied_x"],a["tied_y"])==(1,1)
    assert b["r"] is None and b["status"]=="insufficient"
    ties=rank_result({"items":[pair(1,1),pair(1,2),pair(2,3)]},"X × Y")
    assert ties["r"]==pytest.approx(.866025403784)
    const=rank_result({"items":[pair(1,1),pair(1,2),pair(1,3)]},"X × Y")
    assert const["r"] is None and const["status"]=="constant"
    assert rank_result({"items":[pair(1,1)],"complete":False},"X × Y")["status"]=="incomplete"


def month(m,a,t,n=1,g="甲"):
    return dict(group=g,month=m,actual=a,target=t,target_count=n,rows_count=1)


def test_monthly_targets_pair_per_key_without_copying_target_forward():
    a=month("2026-01",80,100)
    b=month("2026-02",60,50)
    first,second=monthly_targets({"items":[b,a]})["rows"]
    assert first["attainment_pct"]==80 and second["attainment_pct"]==120
    assert second["cumulative_pct"]==pytest.approx(140/150*100)
    assert second["cumulative_net_gap"]==10 and second["cumulative_monthly_gap"]==20
    assert second["cumulative_paired_months"]==2
    b["target_count"]=0
    missing=monthly_targets({"items":[a,b]})["rows"][1]
    assert missing["status"]=="missing_target" and missing["target"] is None
    assert missing["cumulative_actual_all"]==140 and missing["cumulative_actual_matched"]==80
    assert missing["cumulative_paired_months"]==1 and missing["cumulative_incomplete"] is True
    b["target_count"]=2
    conflict=monthly_targets({"items":[a,b]})["rows"][1]
    assert conflict["actual"]==60 and conflict["target"] is None and "2026-02" in conflict["reason"]
    other=monthly_targets({"items":[month("2026-02",None,10),month("2026-02",0,0,g="乙")]})["rows"]
    assert {r["status"] for r in other}=={"missing_actual","zero_target"} and all(r["attainment_pct"] is None for r in other)


@pytest.mark.parametrize(("module","params"),[
    ("rank_correlation",{"group_field":"name","x_field":"actual","y_field":"goal"}),
    ("monthly_target_comparison",{"group_field":"name","month_date_field":"date","actual_field":"actual","target_field":"goal"}),
])
def test_portable_catalog_validates_numeric_and_time_types(module,params):
    schema=module_schema(module)
    assert schema["execution"]=="portable" and "rows" in schema["output_fields"]
    src=metric_module(module)
    spec=src.build_analysis(MetricDefinition("safe_name",module,params=params))
    assert spec.limit is None
    typ={"name":"keyword","actual":"float","goal":"float","date":"date"}
    valid=validate_metric_plan([dict(id="test_",module=module,**params)],set(typ),typ)
    assert valid["ok"],valid
    typ["actual"]="keyword"
    invalid=validate_metric_plan([dict(id="test_",module=module,**params)],set(typ),typ)
    assert not invalid["ok"],invalid
    assert metric_module("pairwise_correlation").module=="pairwise_correlation"
