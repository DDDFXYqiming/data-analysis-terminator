from terminator.analysis.metrics.standalone.result_projection import project
from terminator.api.metric_plan import validate_metric_plan
from terminator.api.modules import module_schema


def test_actual_columns_are_projected_without_join_or_recalculation():
    x=project({"items":[dict(category="甲",n=3),dict(category="乙",n=2)]},"items","category","n")
    assert x["rows"]==[{"key":"甲","value":3},{"key":"乙","value":2}]
    assert x["complete"] and x["source_row_set"]=="items"
    changed=project({"items":[dict(category="甲",money=3)]},"items","category","n")
    assert changed["status"]=="incompatible" and "缺少列：n" in changed["reason"]
    text=project({"items":[dict(category="甲",n="3")]},"items","category","n")
    assert text["status"]=="incompatible"
    truncated=project({"items":[dict(category="甲",n=3)],"complete":False},"items","category","n")
    assert truncated["status"]=="partial" and not truncated["complete"] and truncated["rows"][0]["value"]==3


def test_plan_projection_depends_on_id_not_title_and_rejects_scalar_or_dangling_sources():
    upstream={"id":"cat","module":"aggregate","title":"旧标题","dimensions":[{"key":"category","field":"store"}],
              "measures":[{"key":"n","op":"count"}]}
    scalar={"id":"total","module":"aggregate","measures":[{"key":"n","op":"count"}]}
    projection={"id":"projected","module":"result_projection","inputs":{"source":"cat"},"row_set":"items",
                "key_column":"category","value_column":"n"}
    assert module_schema("result_projection")["upstream_inputs"]==["source"]
    assert validate_metric_plan([upstream,scalar,projection],{"store"},{"store":"keyword"})["ok"]
    assert validate_metric_plan([{**upstream,"title":"改名"},projection])["ok"]
    report=validate_metric_plan([scalar,{**projection,"inputs":{"source":"total"}}])
    assert not report["ok"] and any("标量" in f["hint"] for f in report["findings"])
    report=validate_metric_plan([projection])
    assert not report["ok"] and any("不存在" in f["hint"] for f in report["findings"])
    report=validate_metric_plan([upstream,{**projection,"value_column":"absent"}])
    assert not report["ok"] and any("absent" in f["hint"] for f in report["findings"])
