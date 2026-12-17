from decimal import Decimal

import pytest

from terminator.analysis.metrics.standalone.group_ranking import RankMovement, check_ranking_links, ranking
from terminator.config.schema import MetricDefinition

BASE = dict(rank_object_field="object",rank_group_field="zone",rank_value_field="score")


def make(items, **params):
    facts=[dict(group=group,key=key,value=val) for group,key,val in items]
    return ranking(dict(BASE,**params),dict(items=facts,complete=True,approximate=False))


def compare(cur,prev,**opts):
    definition=MetricDefinition("m","rank_movement",params=opts)
    return RankMovement().normalize(definition,{},{"metric_inputs":{"current":cur,"previous":prev}})


def test_rank_uses_unrounded_values_zero_and_stable_boundary():
    data=[("east","a",Decimal("8.0001")),("east","b",8),("east","c",8),
          ("east","d",0),("east","none",None),("east",None,100),("west","a",7)]
    competition=make(data,rank_limit=2)
    dense=make(list(reversed(data)),rank_ties="dense")
    exact=make(list(reversed(data)),rank_limit=2,rank_boundary="by_rows")
    assert [(v["key"],v["rank"]) for v in competition["ranking"] if v["group"]=="east"]==[
        ("a",1),("b",2),("c",2),("d",4)]
    assert [v["rank"] for v in dense["ranking"] if v["group"]=="east"]==[1,2,2,3]
    assert [v["key"] for v in exact["rows"] if v["group"]=="east"]==["a","b"]
    assert [v["rank"] for v in make(data,rank_ties="ordinal")["ranking"] if v["group"]=="east"]==[1,2,3,4]
    assert "无有效度量 1" in competition["scope"]
    magnitude=[("east","a",Decimal("1000000000000000000000000.000000000001")),
               ("east","z",Decimal("1000000000000000000000000.000000000002"))]
    assert [r["key"] for r in make(magnitude)["rows"]]==["z","a"]


def test_changes_use_full_input_even_if_a_saved_board_shows_one_row():
    cur=make([("g","A",90),("g","C",80),("g","B",80),("g","D",70)],rank_limit=1)
    prev=make([("g","A",90),("g","B",80),("g","C",80),("g","E",70)],rank_limit=1)
    rows={x["key"]:x for x in compare(cur,prev)["rows"]}
    assert rows["B"]["current_rank"]==rows["B"]["previous_rank"]==2 and rows["B"]["movement"]=="持平"
    assert rows["D"]["previous_rank"] is None and rows["D"]["movement"]=="新入榜"
    assert rows["E"]["current_rank"] is None and rows["E"]["movement"]=="离榜"
    assert compare(cur,prev,movement_limit=1)["total"]==5
    assert compare(cur,prev,current_board_only=True)["total"]==4
    bad=make([("g","A",90)],rank_ties="dense")
    assert compare(bad,prev)["status"]=="incompatible"
    cut=ranking(BASE,dict(items=[],complete=False,approximate=False))
    assert compare(cut,prev)["status"]=="incomplete"


def test_saved_link_shape_is_checked_before_running_queries():
    definitions={"a":{"module":"within_group_rank"},"b":{"module":"aggregate"}}
    with pytest.raises(ValueError,match="只能绑定"):
        check_ranking_links({"inputs":{"current":"a","previous":"b"}},definitions)
    with pytest.raises(ValueError,match="两份不同"):
        check_ranking_links({"inputs":{"current":"a","previous":"a"}},definitions)
