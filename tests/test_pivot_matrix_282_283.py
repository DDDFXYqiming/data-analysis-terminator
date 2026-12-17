import os
import uuid

import pytest

from terminator.analysis.metrics.standalone.pivot_matrix import matrices
from terminator.render.table_section import _table


PARAMS = dict(pivot_row_field="region",pivot_column_field="month",pivot_value_field="amount",
              pivot_distinct_field="customer",pivot_hit_field="won",pivot_eligible_field="eligible")


def cell(g,m,s,total,amount,eligible,yes):
    return dict(axis_row=g,axis_col=m,subject=s,records=total,amount=amount,eligible=eligible,converted=yes)


def raw(data, **meta):
    return {"items":data,"complete":True,"approximate":False,**meta}


def values(p, orientation, row):
    match=next(r for r in p[orientation] if r["pivot_group"]==row)
    return {title:match[k] for k,title in p["pivotLabels"][orientation].items()}


def fixture():
    return [cell("东","01","A",1,10,1,1),cell("东","01","B",1,5,1,0),
            cell("东","02","B",2,0,2,0),cell("东","02","C",2,0,2,0),
            cell("西","02","A",2,8,2,1),cell("西","02","D",2,0,2,0),
            cell("合计","01","A",1,0,0,0)]


def test_pivot_exact_distinct_and_ratio_across_both_orientations():
    base=matrices(PARAMS,raw(fixture()))
    assert values(base,"rows","东")["01 · 笔数"]==2
    assert values(base,"rows","东")["01 · 金额"]==15
    assert values(base,"rows","东")["02 · 金额"]==0
    assert values(base,"rows","西")["01 · 金额"] is None
    assert values(base,"transposed","01")["西 · 金额"] is None
    assert values(base,"rows","东")["01 · 去重数"]==values(base,"rows","东")["02 · 去重数"]==2
    assert values(base,"rows","东")["总计列 · 去重数"]==3
    assert values(base,"rows","总计")["总计列 · 去重数"]==4
    assert values(base,"rows","合计")["行类型"]=="分组"
    assert values(base,"transposed","总计")["总计列 · 转化率（%）"]==20
    assert base["conversionEvidence"]=={"numerator":2,"denominator":10}
    toggled=matrices({**PARAMS,"pivot_row_total":False},raw(fixture()))
    assert values(toggled,"rows","东")["总计列 · 去重数"] is None
    assert values(toggled,"rows","总计")["01 · 去重数"]==values(base,"rows","总计")["01 · 去重数"]
    assert values(toggled,"transposed","总计")["总计列 · 去重数"]==4


def test_csv_month_growth_keeps_existing_ids_format_and_hidden_state_in_export():
    base=matrices(PARAMS,raw(fixture()))
    original=next(k for k,v in base["pivotLabels"]["rows"].items() if v=="01 · 金额")
    suppressed=next(k for k,v in base["pivotLabels"]["rows"].items() if v=="01 · 笔数")
    after=matrices(PARAMS,raw(fixture()+[cell("东","03","A",1,3,0,0)]))
    assert after["pivotLabels"]["rows"][original]=="01 · 金额"
    lines="\n".join(_table(after,dict(rows="rows",columns=[{"key":original,"label":"一期金额","format":"float"}],
                                       pivot_known_columns={"rows":[original,suppressed]},limit=1)))
    assert "一期金额" in lines and "03 · 金额" in lines and "01 · 笔数" not in lines
    assert "总计" in lines and "26" in lines


def test_overwide_dimensions_are_reported_without_partial_totals():
    wide=[cell("east",str(i),"A",1,1,1,0) for i in range(81)]
    out=matrices(PARAMS,raw(wide))
    assert not out["rows"] and out["transposed"] and "范围太宽" in out["pivotLimits"]["rows"]
    assert out["totalDistinct"]==1 and out["totalRecords"]==81
    out=matrices(PARAMS,raw(wide,complete=False))
    assert not out["rows"] and not out["transposed"] and out["status"]=="incomplete"


def test_pivot_real_es_recalculates_totals_without_crossing_duplicate_subjects():
    url=os.getenv("TEST_ES_URL")
    if not url:
        pytest.skip("no isolated TEST_ES_URL")
    from elasticsearch import Elasticsearch
    from terminator.analysis.metrics.execution import execute_metrics
    es=Elasticsearch(url)
    index="test_pivot_"+uuid.uuid4().hex
    try:
        es.indices.create(index=index,mappings={"properties":{
            "region":{"type":"keyword"},"month":{"type":"keyword"},"customer":{"type":"keyword"},
            "amount":{"type":"double"},"won":{"type":"boolean"},"eligible":{"type":"boolean"},
        }})
        records=[("东","01","A",5,True,True),("东","01","B",0,False,True),("东","02","B",3,True,False),
                 ("东","02","C",0,False,True),("西","02","A",2,False,True),("西","02","D",0,False,True)]
        for n,(region,month,customer,amount,won,eligible) in enumerate(records):
            es.index(index=index,id=str(n),document=dict(region=region,month=month,customer=customer,amount=amount,won=won,eligible=eligible))
        es.indices.refresh(index=index)
        types=dict(region="keyword",month="keyword",customer="keyword",amount="float",won="boolean",eligible="boolean")
        ctx={"es_index":index,"data_profile":{"engine":"elasticsearch","field_types":types}}
        out=execute_metrics(es,("p",),[dict(id="p",module="pivot_matrix",**PARAMS)],ctx)["p"]
        assert out["totalAmount"]==10 and out["totalDistinct"]==4
        assert out["conversionEvidence"]=={"numerator":1,"denominator":5}
        assert values(out,"rows","总计")["总计列 · 转化率（%）"]==20
        assert values(out,"rows","东")["总计列 · 去重数"]==3
    finally:
        if es.indices.exists(index=index):
            es.indices.delete(index=index)
        es.close()
