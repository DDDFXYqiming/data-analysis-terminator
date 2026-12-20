from types import SimpleNamespace as NS

import pytest

from terminator.analysis.metrics import execution
from terminator.analysis.metrics.result_contract import composition_coverage, composition_fields, describe
from terminator.analysis.metrics.standalone.result_key_join import align, check_binding, mark_native_exact, parse
from terminator.config.schema import MetricDefinition


quality = {"id":"quality","module":"elapsed_duration_audit","duration_quality_axes":["region","@month"]}
records = {"id":"orders","module":"aggregate","dimensions":[{"key":"month","field":"date","grain":"month"},
    {"key":"zone","field":"region"}],"measures":[{"key":"received","field":"num","op":"sum","unit":"件"}]}


def config(**changes):
    return {"id":"wide","module":"result_key_join","inputs":{"left":"orders","right":"quality"},
            "join_keys":["month","zone"],"join_left_rows":"items","join_left_keys":["month","zone"],
            "join_right_rows":"quality_detail_rows","join_right_keys":["axis2","axis1"],
            "join_left_columns":["received=received"],"join_right_columns":["count=checked","overdue=late"],
            "join_mode":"full",**changes}


def facts():
    return {"left":{"complete":True,"units":{"received":"件"},"items":[
        {"month":"02","zone":"001","received":0,"private":"SHOULD-NOT-RELAY"},
        {"month":"01","zone":"001","received":5},
        {"month":"03","zone":None,"received":9},
        {"month":"03","zone":"1","received":6},
    ]},"right":{"rowset_coverage":{"quality_detail_rows":"complete"},"_join_units":{"quality_detail_rows":{"count":"条"}},
              "truncatedRowSets":["quality_low_score_sample_rows"],"quality_detail_rows":[
        {"axis1":"001","axis2":"02","count":1,"overdue":None},
        {"axis1":"001","axis2":"01","count":4,"overdue":0},
        {"axis1":"001","axis2":"03","count":2,"overdue":1},
        {"axis1":None,"axis2":"03","count":7,"overdue":4},
        {"axis1":1,"axis2":"03","count":3,"overdue":1},
    ]}}


def test_full_aligns_only_exact_typed_composite_keys_keeps_empty_independently():
    result=align(parse(config()),facts())
    assert result["joinCounts"]==dict(matched=2,leftOnly=1,rightOnly=2,leftEmpty=1,rightEmpty=1)
    assert [r["join_state"] for r in result["rows"]]==[
        "matched","matched","right_only","right_only","left_only","left_empty_key","right_empty_key"]
    assert result["rows"][0]==dict(month="01",zone="001",received=5,checked=4,late=0,join_state="matched")
    assert result["rows"][1]==dict(month="02",zone="001",received=0,checked=1,late=None,join_state="matched")
    assert len({type(r["zone"]) for r in result["rows"] if r["zone"]==1 or r["zone"]=="1"})==2
    assert result["units"]=={"received":"件","checked":"条"}
    assert "SHOULD-NOT-RELAY" not in repr(result)
    left=align(parse(config(join_mode="left",join_sort="received",join_direction="desc")),facts())
    assert [r["received"] for r in left["rows"]]==[9,6,5,0]
    result["rows"].reverse()
    reordered=facts()
    for role, key in (("left","items"),("right","quality_detail_rows")):reordered[role][key].reverse()
    assert align(parse(config()),reordered)["rows"]==list(reversed(result["rows"]))


@pytest.mark.parametrize("changed, message", [
    ({"complete":None}, "没有全量"),
    ({"complete":False}, "部分"),
    ({"approximate":True}, "近似"),
    ({"rowset_coverage":{"items":"unknown"}}, "没有全量"),
    ({"truncatedRowSets":["items"]}, "部分"),
    ({"_error":"hidden diagnostic"}, "授权"),
])
def test_missing_or_limited_does_not_supply_null_join_as_if_complete(changed,message):
    f=facts()
    f["left"].update(changed)
    with pytest.raises(ValueError,match=message):
        align(parse(config()),f)


def test_runtime_duplicate_and_absent_column_are_locatable_and_do_not_produce_partial_output():
    f=facts()
    f["right"]["quality_detail_rows"].append(f["right"]["quality_detail_rows"][0])
    with pytest.raises(ValueError,match="源第 1 和 6 行"):
        align(parse(config()),f)
    f=facts(); f["right"]["quality_detail_rows"][1].pop("overdue")
    with pytest.raises(ValueError,match="第 2 行缺少"):
        align(parse(config()),f)
    f=facts();f["right"]["quality_detail_rows"]=[]
    assert align(parse(config(join_mode="left")),f)["rows"][0]["checked"] is None


def test_schema_requires_exact_grain_and_explicit_columns_and_keeps_legacy_result_projection():
    sources={"orders":records,"quality":quality}
    check_binding(config(),sources)
    with pytest.raises(ValueError,match="完整粒度"):
        check_binding(config(join_keys=["zone"],join_left_keys=["zone"],join_right_keys=["axis1"]),sources)
    with pytest.raises(ValueError,match="未公开"):
        check_binding(config(join_right_rows="quality_low_score_rows"),sources)
    with pytest.raises(ValueError,match="公开的数值"):
        check_binding(config(join_left_columns=["secret=received"]),sources)
    with pytest.raises(ValueError,match="未公开"):
        check_binding(config(),{**sources,"orders":{**records,"limit":4}})
    shape=describe("result_key_join",config())
    fields=composition_fields(shape,"rows")
    assert set(fields)=={"month","zone","received","checked","late"}
    assert "join_state" not in shape["rowSets"]["rows"]
    assert describe("result_projection",{})["rowSets"]["rows"]["value"]["type"]=="number"


def test_quality_marker_requires_fresh_complete_exact_native_page_scan(monkeypatch):
    native=MetricDefinition("quality","elapsed_duration_audit",params={"duration_quality_axes":["region","@month"]})
    prior={"quality_detail_rows":[{"axis1":"A","axis2":"02","count":2}]}
    assert composition_coverage(prior,"quality_detail_rows")=="unknown"
    assert mark_native_exact(native,prior,3) is prior
    assert mark_native_exact(native,{**prior,"rowset_coverage":{"quality_detail_rows":"unknown"}},2).get("_join_units") is None
    assert mark_native_exact(native,{**prior,"truncatedRowSets":["quality_detail_rows"]},2).get("_join_units") is None

    class FakeQuality:
        def requires_exact_scan(self,d):return True
        def normalize_pages(self,d,pages,context):
            for hits in pages: assert hits
            return prior

    def generator(total,hits,rel="eq"):
        def pages(*_):
            yield {"hits":{"total":{"value":total,"relation":rel},"hits":[{}]*hits}}
        return pages

    req=NS(definition=native,module=FakeQuality(),record_scope=None,context={},body={})
    monkeypatch.setattr(execution,"scroll_pages",generator(2,2))
    good=execution._normalize_scanned(None,"fixture",req,{},None,0,1)
    assert composition_coverage(good,"quality_detail_rows")=="complete" and "rowset_coverage" not in prior
    for pages in (generator(3,2),generator(2,2,"gte")):
        monkeypatch.setattr(execution,"scroll_pages",pages)
        with pytest.raises(execution.IncompleteSearch):
            execution._normalize_scanned(None,"fixture",req,{},None,0,1)
        assert "rowset_coverage" not in prior


def test_shared_scan_does_not_upgrade_unregistered_paired_result(monkeypatch):

    native=MetricDefinition("quality","elapsed_duration_audit",params={"duration_quality_axes":["region"]})
    other=MetricDefinition("comparison","unknown_module")
    good={"quality_detail_rows":[{"axis1":"A","count":2}]}
    unrelated={"quality_detail_rows":[{"axis1":"A","count":2}],"side":"unregistered"}

    class Scan:
        def __init__(self,exact,result):
            self.exact,self.result=exact,result
        def requires_exact_scan(self,definition):return self.exact
        def record_collector(self,definition,context):return NS(consume=lambda page:None,finish=lambda:self.result)

    def frames(*_):
        yield {"hits":{"total":{"value":2,"relation":"eq"},"hits":[{},{}]}}
    monkeypatch.setattr(execution,"scroll_pages",frames)
    left=NS(definition=native,module=Scan(True,good),record_scope=None,context={},body={"_source":["safe"]})
    right=NS(definition=other,module=Scan(False,unrelated),record_scope=None,context={},body={"_source":["safe"]})
    one, finishes=execution._normalize_scanned(None,"fixture",left,{},None,0,2,partners=(right,))
    assert composition_coverage(one,"quality_detail_rows")=="complete"
    assert finishes[right.definition.id]() is unrelated and "rowset_coverage" not in unrelated
