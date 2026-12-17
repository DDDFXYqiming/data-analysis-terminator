import os
import uuid

import pytest

from terminator.analysis.metrics.standalone.scope_metrics import criterion, object_conversion, scope_share
from terminator.render.table_section import _table


BASE={"share_key_field":"store","share_parent_field":"region","share_amount_field":"amount"}


def source(items,**meta):
    return dict(items=items,complete=True,approximate=False)|meta


def item(child,group,x):
    return {"item":child,"parent":group,"value":x}


def test_divisors_and_display_limits_have_separate_semantics():
    facts=[item("甲","东",20),item("乙","东",30),item("丙","西",50)]
    assert scope_share(BASE,source(facts))["allTotal"]==100
    parent=scope_share({**BASE,"share_basis":"share_parent"},source(facts))
    assert next(r for r in parent["rows"] if r["key"]=="甲")["pct"]==40
    selected=scope_share({**BASE,"share_basis":"share_selected","share_filter_field":"store","share_filter_values":"甲，丙"},source(facts))
    assert selected["selectedTotal"]==70 and selected["allTotal"]==100
    assert next(r for r in selected["rows"] if r["key"]=="甲")["pct"]==pytest.approx(28.5714286)
    prev=scope_share({**BASE,"share_top_n":1},source(facts))
    assert prev["rows"][0]["key"]=="丙" and prev["rows"][0]["pct"]==50 and prev["groups"]==3
    zeros=scope_share(BASE,source([item("甲","东",0),item("甲","西",0)]))
    assert len(zeros["rows"])==2 and all(r["pct"] is None and r["state"]=="分母为零" for r in zeros["rows"])
    assert scope_share(BASE,source(facts,complete=False))["status"]=="incomplete"


def test_exact_object_sets_not_hit_counts_or_group_sums():
    items=[
      dict(group="east",object_key="A",records=1,base_hits=1,conversion_hits=0),
      dict(group="east",object_key="B",records=4,base_hits=2,conversion_hits=2),
      dict(group="west",object_key="B",records=2,base_hits=1,conversion_hits=1),
      dict(group="east",object_key="C",records=1,base_hits=0,conversion_hits=1),
      dict(group="east",object_key=None,records=2,base_hits=1,conversion_hits=1)]
    out=object_conversion(source(items),True)
    assert [out[k] for k in ("baseObjects","convertedObjects","rate","onlyConversion","excluded")]==[2,1,50,1,2]
    assert sum(r["converted"] for r in out["rows"][1:])==2
    payouts=[dict(x,base_hits=0) for x in items if x["conversion_hits"]]
    zero=object_conversion(source(payouts),False)
    assert zero["baseObjects"]==0 and zero["rate"] is None and zero["onlyConversion"]==2
    assert not object_conversion(source(items,approximate=True),True)["rows"]
    assert "对象转化率（%）" in "\n".join(_table(out,{}))


def test_typed_comparisons_support_zero_false_and_explicit_null():
    assert criterion({"base_field":"qty","base_value":0},"base",{"qty":"integer"}).value==0
    assert criterion({"base_field":"ok","base_value":False},"base",{"ok":"boolean"}).value is False
    assert criterion({"base_field":"ok","base_op":"is_null"},"base",{"ok":"boolean"}).value is None


def test_real_es_respects_profile_rules_and_merges_objects_across_groups():
    url=os.getenv("TEST_ES_URL")
    if not url:
        pytest.skip("no isolated TEST_ES_URL")
    from elasticsearch import Elasticsearch
    from terminator.analysis.metrics.execution import execute_metrics
    es=Elasticsearch(url)
    index="test_scope_"+uuid.uuid4().hex
    try:
        types=dict(region="keyword",store="keyword",amount="float",entity="keyword",evt="keyword")
        es.indices.create(index=index,mappings={"properties":{k:{"type":"double" if t=="float" else t} for k,t in types.items()}})
        rows=[
          ("东","甲",20,"A","到店"),("东","乙",30,"B","到店"),("西","丙",50,"B","付款"),
          ("西","丙",0,"B","到店"),("东","乙",0,"B","付款"),("东","乙",0,"C","付款"),
          ("隔离组","不在本方案",999,"Z","到店"),("隔离组","不在本方案",999,"Z","付款")]
        for n,(region,store,amount,entity,evt) in enumerate(rows):
            es.index(index=index,id=str(n),document=dict(region=region,store=store,amount=amount,entity=entity,evt=evt))
        es.indices.refresh(index=index)
        ctx={"es_index":index,"data_profile":{"engine":"elasticsearch","field_types":types,
              "row_filters":[dict(field="region",op="ne",value="隔离组")]}}
        metrics=[dict(id="s",module="scope_share",**BASE,share_top_n=1),
                 dict(id="c",module="object_conversion",conversion_object_field="entity",conversion_group_field="region",
                      base_field="evt",base_value="到店",conversion_field="evt",conversion_value="付款")]
        out=execute_metrics(es,("s","c"),metrics,ctx)
        assert out["s"]["allTotal"]==100 and out["s"]["rows"][0]["pct"]==50
        assert [out["c"][k] for k in ("baseObjects","convertedObjects","rate","onlyConversion")]==[2,1,50,1]
    finally:
        if es.indices.exists(index=index):
            es.indices.delete(index=index)
        es.close()


def test_monthly_conversion_keeps_only_observed_months_and_explicit_gaps():
    items=[
        {"group":"2026-06","object_key":"a","records":1,"base_hits":1,"conversion_hits":1},
        {"group":"2026-06","object_key":"b","records":1,"base_hits":1,"conversion_hits":0},
        {"group":"2026-08","object_key":"a","records":1,"base_hits":1,"conversion_hits":0},
    ]
    out=object_conversion(source(items),True,monthly=True)
    assert out["rows"][0]["group"]=="全部"
    assert [(r["group"],r["base"],r["pct"]) for r in out["groupRows"]]==[
        ("2026-06",2,50.0),("2026-07",None,None),("2026-08",1,0.0)]


def test_actual_month_labels_follow_observed_data_and_disclose_missing_dates():
    from datetime import date
    from terminator.analysis.metrics.standalone.scope_metrics import actual_month_labels

    single=actual_month_labels([date(2026,7,1)],True)
    assert single["monthLabelSpaced"]=="7 月"
    assert single["monthLabelIso"]=="2026-07"
    assert actual_month_labels([date(2026,6,1),date(2026,7,1)],True)["monthLabel"]=="2026年6月至2026年7月"
    assert actual_month_labels([date(2026,7,1)],False)["monthLabelShort"]=="期间待核对"
