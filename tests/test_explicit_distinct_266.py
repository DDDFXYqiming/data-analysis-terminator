import pytest
from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.metrics.standalone.explicit_distinct import estimate
from terminator.data import dataset


def test_explicit_capacity_pins_only_scoped_text_and_preserves_exact_option(tmp_path,caplog):
    p=tmp_path/"profiles"/"summary"
    p.mkdir(parents=True)
    schema={"person":"keyword","region":"keyword"}
    data=dict(engine="duckdb",dataset_id=dataset.new_id(),field_types=schema)
    records=[{"person":str(i%10_000+1),"region":"有效区域"} for i in range(20_000)]
    records+=[{"person":"不同范围","region":"外区"},{"person":None,"region":"有效区域"}]
    dataset.publish_rows(p,data,schema,lambda:(len(records),iter(records)),replace=True,expected=0)
    ctx=dict(profile_path=str(p),data_profile={**data,"row_filters":[dict(field="region",op="eq",value="有效区域")]})
    base=dict(module="explicit_distinct",id="m",distinct_field="person")
    def evaluate(**params):
        return execute_metrics(None,("m",),[dict(base,**params)],ctx)["m"]
    exact=evaluate()
    assert exact["distinct"]==10_000 and exact["skippedRows"]==1 and exact["capacity"] is None and not exact["approximate"]
    for capacity in (128,4096):
        estimated=evaluate(distinct_mode="estimated",distinct_capacity=capacity)
        assert estimated["capacity"]==capacity and estimated["approximate"] and estimated["rows"][0]["sampled"]
        assert abs(estimated["distinct"]-10_000) < 2_500
    with pytest.raises(RuntimeError,match="128–16384"):
        evaluate(distinct_mode="estimated",distinct_capacity=127)
    with pytest.raises(RuntimeError,match="精确模式不使用"):
        evaluate(distinct_mode="exact",distinct_capacity=128)


def test_estimation_is_deterministic_and_small_sample_still_explicit(tmp_path):
    gen=[{"k":str(i)} for i in range(512)]*2
    assert estimate(enumerate(gen),"k",128)==estimate(enumerate(reversed(gen)),"k",128)
    assert estimate(enumerate([{"k":"01"},{"k":"1"},{"k":None},{"k":"01"}]),"k",128)==(2,3,1,False)
    p=tmp_path/"profiles"/"tiny"
    p.mkdir(parents=True)
    data={"engine":"duckdb","dataset_id":dataset.new_id(),"field_types":{"k":"keyword"}}
    rows=[{"k":"01"},{"k":"1"},{"k":None},{"k":"01"}]
    dataset.publish_rows(p,data,data["field_types"],lambda:(len(rows),iter(rows)),replace=True,expected=0)
    res=execute_metrics(None,("m",),[dict(id="m",module="explicit_distinct",distinct_field="k",
                       distinct_mode="estimated",distinct_capacity=128)],dict(profile_path=str(p),data_profile=data))["m"]
    assert res["distinct"]==2 and res["approximate"] and not res["rows"][0]["sampled"] and "估算" in res["scope"]
