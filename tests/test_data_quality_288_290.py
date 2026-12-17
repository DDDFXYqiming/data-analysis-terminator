from datetime import datetime
import pytest

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.metrics.standalone.latest_key_rows import choose
from terminator.analysis.metrics.standalone.quality_columns import parse_rules
from terminator.data import dataset
from terminator.data.link_sources import publish_auxiliary


def scenario(tmp_path):
    path=tmp_path/"profiles"/"quality"
    path.mkdir(parents=True)
    data=dict(engine="duckdb",dataset_id=dataset.new_id(),field_types=dict(
        shop="keyword", at="datetime", rev="integer", amount="float", area="keyword"))
    d=lambda h:datetime(2026,1,1,h)
    records=[dict(shop="A",at=d(9),rev=1,amount=10,area="可见"),
             dict(shop="A",at=d(10),rev=1,amount=12,area="可见"),
             dict(shop="B",at=d(8),rev=1,amount=5,area="可见"),
             dict(shop="N",at=d(8),rev=1,amount=900,area="范围外")]
    dataset.publish_rows(path,data,data["field_types"],lambda:(len(records),iter(records)),replace=True,expected=0)
    ctx=dict(profile_path=str(path),data_profile={**data,"row_filters":[dict(field="area",op="eq",value="可见")]})
    return path,data,records,ctx


def test_latest_and_earliest_use_scope_and_totals_not_sampled_rows(tmp_path):
    _,_,_,ctx=scenario(tmp_path)
    cfg=dict(id="latest",module="latest_key_rows",revision_keys=["shop"],revision_time="at",revision_amount="amount",revision_limit=1)
    a=execute_metrics(None,("latest",),[cfg],ctx)["latest"]
    assert [a[k] for k in ("beforeRows","keptRows","excludedRows","beforeAmount","keptAmount","excludedAmount")]==[3,2,1,27,17,10]
    assert len(a["rows"])==1 and a["truncatedRowSets"]==["rows"]
    b=execute_metrics(None,("latest",),[dict(cfg,revision_mode="earliest")],ctx)["latest"]
    assert (b["keptRows"],b["keptAmount"])==(2,15)
    all_rows=execute_metrics(None,("latest",),[dict(cfg,revision_mode="keep_all")],ctx)["latest"]
    assert (all_rows["keptRows"],all_rows["keptAmount"])==(3,27)


def test_time_conflicts_keep_every_candidate_without_stable_order(tmp_path):
    _,_,records,_=scenario(tmp_path)
    records=[*records[:3],dict(records[1],rev=2,amount=20),dict(records[1],shop=None,amount=2),dict(records[1],shop=None,amount=3)]
    a=choose(enumerate(records,1),["shop"],"at",None,"amount","latest",100,1)
    assert a["ambiguousGroups"]==1 and a["auditRows"][0]["affected"]==3 and a["beforeRows"]==a["keptRows"]==6
    b=choose(enumerate(records,1),["shop"],"at","rev","amount","latest",100,1)
    c=choose(enumerate(reversed(records),1),["shop"],"at","rev","amount","latest",100,1)
    assert (b["keptRows"],b["keptAmount"],b["emptyKeyRows"])==(4,30,2)
    assert (b["keptRows"],b["keptAmount"])==(c["keptRows"],c["keptAmount"])
    assert {r["rev"] for r in b["rows"] if r["shop"]=="A"}=={2}


def test_quality_counts_once_and_distinguishes_missing_column_or_unknown_null(tmp_path):
    path,data,rows,ctx=scenario(tmp_path)
    raw="编号,分数,等级\na,,坏\nb,abc,好\nc,-1,好\nd,0,好\ne,100,好\n"
    publish_auxiliary(path,data,raw.encode(),0)
    cfg=dict(id="quality",module="column_quality",quality_source="auxiliary",
             quality_rules={"分数":{"type":"integer","min":0,"max":100},"等级":{"values":["好"]},"无此列":{}})
    a=execute_metrics(None,("quality",),[cfg],ctx)["quality"]
    score=a["rows"][0]
    assert [score[k] for k in ("total","blank","format_error","out_of_range","valid")]==[5,1,1,1,2]
    assert a["affectedRows"]==3 and a["missingColumns"]==["无此列"]
    assert all(row.keys()=={"field","row","reason"} for row in a["auditRows"])
    cfg["quality_rules"]["分数"]["min"]=-1
    b=execute_metrics(None,("quality",),[cfg],ctx)["quality"]
    assert b["rows"][0]["valid"]==3
    primary=[*rows,dict(rows[0],amount=None)]
    dataset.publish_rows(path,data,data["field_types"],lambda:(len(primary),iter(primary)),replace=True,expected=1)
    c=execute_metrics(None,("quality",),[dict(cfg,quality_source="primary",quality_rules={"amount":{"type":"integer"}})],ctx)["quality"]
    assert c["uncertainRows"]==1 and c["rows"][0]["unknown"]==1 and c["rows"][0]["blank"]==0
    with pytest.raises(ValueError,match="无效"):
        parse_rules({"amount":{"type":"integer","min":7,"max":0}})
