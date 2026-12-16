from datetime import datetime

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.entry_event_analysis import cohort, funnel
from terminator.analysis.portable.definition import bucket_name
from terminator.analysis.portable.elasticsearch import _dimension_key, _sources
from terminator.analysis.portable.query import Query
from terminator.config.schema import MetricDefinition


def row(key,t,event,channel=None,n=1):
    return dict(entity=key,time=t,event=event,channel=channel,count=n)


def t(d,h=9,m=0):
    return f"2026-06-{d:02d}T{h:02d}:{m:02d}:00Z"


def test_first_eligible_channel_uses_full_event_history_and_strict_time_order():
    rows=[row("A",t(1),"浏览","广告"),row("B",t(1),"浏览","广告"),
          row("A",t(1,9,1),"浏览","自然"),row("A",t(1,10),"付款","自然"),
          row("C",t(1),"浏览","自然"),row("C",t(1,10),"付款","自然")]
    p=dict(event_steps=["浏览","付款"],observation_end="2026-06-03",window_hours=24)
    a=funnel({"items":rows},p)
    assert (a["entity_count"],a["final_count"])==(3,2)
    assert {r["group"]:(r["final_count"],r["entered"]) for r in a["rows"]}=={"广告":(1,2),"自然":(1,1),"全部":(2,3)}
    rows[-1]["time"]=t(1)
    b=funnel({"items":rows},p)
    assert b["final_count"]==1
    assert {r["group"]:r["final_count"] for r in b["rows"]}["自然"]==0
    sessions=funnel({"items":rows},dict(p,observation_end="2026-06-01"))
    assert sessions["pending"]==2
    assert funnel({"items":rows,"complete":False},p)["status"]=="incomplete"


def test_cohort_dedup_and_waiting_and_business_week_boundary():
    rows=[row("A",t(1),"注册"),row("B",t(1),"注册"),row("B",t(1,8),"活跃"),
          row("A",t(2),"活跃",n=2),row("A",t(2,10),"活跃"),row("C",t(2),"注册"),row("B",t(3),"活跃")]
    p=dict(register_event="注册",retained_event="活跃",grain="day",observation_end="2026-06-03",max_age=2)
    result={(r["cohort"],r["age"]):r for r in cohort({"items":rows},p)["rows"]}
    d1,d2="2026-06-01","2026-06-02"
    assert result[d1,0]["retained"]==0
    assert (result[d1,1]["retained"],result[d1,1]["cohort_size"])==(1,2)
    assert (result[d1,2]["retained"],result[d1,2]["cohort_size"])==(1,2)
    assert result[d2,1]["retained"]==0 and result[d2,2]["retained"] is None
    assert result[d2,2]["observation_status"]=="pending"
    events=[row("E",t(7,12),"注册"),row("E",t(7,17),"活跃")]
    weekly=cohort({"items":events},dict(p,business_timezone="+08:00",grain="week",observation_end="2026-06-14",week_start="mon"))
    assert weekly["rows"][1]["period"]=="2026-06-08" and weekly["rows"][1]["retained"]==1


def test_instant_dimension_requires_actual_datetime_and_es_uses_exact_term_key():
    m=metric_module("entry_channel_funnel")
    fields={"event_entity_field":"who","event_time_field":"ts","event_action_field":"evt","entry_channel_field":"ch"}
    spec=m.build_analysis(MetricDefinition("ca","entry_channel_funnel",params=fields))
    types={"who":"keyword","ts":"datetime","evt":"keyword","ch":"keyword"}
    spec.check_fields(types)
    with pytest.raises(ValueError,match="带时分秒"):
        spec.check_fields({**types,"ts":"date"})
    q=Query(spec,types,(),"UTC")
    assert "terms" in _sources(q,None)[1]["d1"]
    x=_dimension_key(q,{"d0":"1","d1":1001,"d2":"浏览","d3":"广告"})
    assert x[1]==bucket_name(datetime(1970,1,1,0,0,1,1000),"instant")


def test_es_instants_count_same_day_steps_only_when_strictly_later():
    import os
    import uuid
    from elasticsearch import Elasticsearch
    from terminator.analysis.metrics.execution import execute_metrics

    url=os.getenv("TEST_ES_URL")
    if not url:
        pytest.skip("no disposable TEST_ES_URL")
    es=Elasticsearch(url)
    index="test_event_instants_"+uuid.uuid4().hex
    try:
        es.indices.create(index=index,mappings={"properties":{
            "who":{"type":"keyword"},"ts":{"type":"date"},"evt":{"type":"keyword"},"ch":{"type":"keyword"},
        }})
        facts=[
            ("A","2026-06-01T09:00:00.001Z","浏览","广告"),
            ("A","2026-06-01T09:00:00.002Z","付款","自然"),
            ("B","2026-06-01T09:00:00.001Z","浏览","自然"),
            ("B","2026-06-01T09:00:00.001Z","付款","自然"),
        ]
        for i,(who,stamp,name,channel) in enumerate(facts):
            es.index(index=index,id=str(i),document=dict(who=who,ts=stamp,evt=name,ch=channel))
        es.indices.refresh(index=index)
        types={"who":"keyword","ts":"datetime","evt":"keyword","ch":"keyword"}
        params={"event_entity_field":"who","event_time_field":"ts","event_action_field":"evt",
                "entry_channel_field":"ch","event_steps":["浏览","付款"],"observation_end":"2026-06-03","window_hours":24}
        result=execute_metrics(es,("event_task",),[dict(id="event_task",module="entry_channel_funnel",**params)],
                               {"es_index":index,"data_profile":{"field_types":types,"engine":"elasticsearch"}})["event_task"]
        assert result["entity_count"]==2 and result["final_count"]==1
        assert {r["group"]:r["final_count"] for r in result["rows"]}=={"全部":1,"广告":1,"自然":0}
    finally:
        if es.indices.exists(index=index):
            es.indices.delete(index=index)
        es.close()
