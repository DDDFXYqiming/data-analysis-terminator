from decimal import Decimal
import os
import uuid

import pytest

from terminator.analysis.metrics.standalone.formulas import MetricFormula, check_formula_links, row_results
from terminator.analysis.portable.expression import ExpressionError, compile_expression, evaluate
from terminator.config.schema import MetricDefinition


def test_formula_positions_precedence_unicode_and_no_function_execution():
    names={"收入","成本","费用"}
    vals={"收入":Decimal(120),"成本":Decimal(70),"费用":Decimal(10)}
    node=compile_expression("(收入−成本−费用)/收入",names)
    assert float(evaluate(node,vals))==pytest.approx(1/3)
    assert evaluate(compile_expression("-2+3×(2+1)",{}),{})==7
    with pytest.raises(ExpressionError,match="第 7 字：缺少右括号"):
        compile_expression("(收入−成本",names)
    with pytest.raises(ExpressionError,match="第 1 字：公式不支持调用函数"):
        compile_expression("sqrt(收入)",names)
    with pytest.raises(ExpressionError,match="除数为零"):
        evaluate(node,dict(vals,收入=Decimal(0)))


def test_references_stable_decimal_value_and_alias_guard():
    p=dict(formula_expression="(收入-成本-费用)/收入",formula_percent=True,
           formula_bindings=["收入=values.x","成本=values.x","费用=values.x"])
    references={"收入":"a","成本":"b","费用":"c"}
    definition=MetricDefinition("f","metric_formula",params=p,inputs=references)
    sources={key:dict(id=key,module="aggregate",title="已改显示名",measures=[dict(key="x",op="count")])
             for key in ("a","b","c")}
    check_formula_links(dict(id="f",inputs=references,**p),sources)
    data={k:{"values":{"x":x},"complete":True,"approximate":False} for k,x in (("收入",120),("成本",70),("费用",10))}
    m=MetricFormula()
    out=m.normalize(definition,{},dict(metric_inputs=data))
    assert out["value"]==pytest.approx(1/3) and out["shown"]=="33.33%"
    assert m.normalize(definition,{},dict(metric_inputs={**data,"费用":{}}))["status"]=="undefined"
    with pytest.raises(ValueError,match="自身"):
        check_formula_links(dict(id="a",inputs=references,**p),sources)
    with pytest.raises(ValueError,match="标量"):
        check_formula_links(dict(id="f",inputs=references,**p),
                            {**sources,"a":dict(sources["a"],dimensions=[dict(key="g",field="store")])})


def test_ordered_lazy_case_and_row_aggregates_keep_missing_rows():
    ctx={"data_profile":{"field_types":dict(d="float",u="boolean",qty="float",price="float",grp="string")}}
    raw={"complete":True,"approximate":False,"items":[
        dict(p1=None,p2=False,records=1),dict(p1=4,p2=True,records=1),dict(p1=4,p2=False,records=1),dict(p1=3,p2=False,records=1)]}
    p=dict(formula_bindings=["时长=d","紧急=u"],case_conditions=["时长==null","时长>=4 and 紧急==true","时长>=4"],
           case_results=['"待补"','"优先"','"超时"'],case_default='"正常"')
    assert [b["records"] for b in row_results("case_calculation",p,raw,ctx)["branchRows"]]==[1,1,1,1]
    reordered={**p,"case_conditions":[p["case_conditions"][i] for i in (0,2,1)],"case_results":[p["case_results"][i] for i in (0,2,1)]}
    assert [b["records"] for b in row_results("case_calculation",reordered,raw,ctx)["branchRows"]]==[1,2,0,1]
    with pytest.raises(ValueError,match="返回值类型"):
        row_results("case_calculation",{**p,"case_default":"5"},raw,ctx)
    rows={"complete":True,"approximate":False,"items":[dict(p1=2,p2=10,p3="east",records=1),
                dict(p1=3,p2=4,p3="west",records=1),dict(p1=5,p2=None,p3="west",records=1)]}
    product=dict(formula_bindings=["数量=qty","单价=price"],formula_expression="数量*单价",formula_group_field="grp")
    out=row_results("row_formula",product,rows,ctx)
    assert out["total"]==32 and out["excluded"]==1
    assert out["groupRows"][-1]["value"]==12 and out["groupRows"][-1]["excluded"]==1
    lazy=dict(formula_bindings=["数量=qty","单价=price"],case_kind="number",case_conditions=["数量==0"],
              case_results=["null"],case_default="单价/数量")
    v=row_results("case_calculation",lazy,dict(items=[dict(p1=0,p2=20,records=1)],complete=True,approximate=False),ctx)
    assert v["rows"][0]["state"]=="明确留空" and v["rows"][0]["value"] is None


def test_es_actual_scalar_dag_reuses_dependencies_and_row_formulas(monkeypatch):
    url=os.getenv("TEST_ES_URL")
    if not url:
        pytest.skip("no isolated TEST_ES_URL")
    from elasticsearch import Elasticsearch
    from terminator.analysis.metrics.execution import execute_metrics
    from terminator.analysis.portable import runtime
    es=Elasticsearch(url)
    index="test_formula_"+uuid.uuid4().hex
    seen=[]
    real=runtime.run
    def trace(query,mid,context):
        seen.append(mid)
        return real(query,mid,context)
    monkeypatch.setattr(runtime,"run",trace)
    try:
        fields=("income","cost","fee","qty","price")
        es.indices.create(index=index,mappings={"properties":{k:{"type":"double"} for k in fields}})
        for i,values in enumerate([(100,50,5,2,10),(20,20,5,3,4),(0,0,0,2,None)]):
            es.index(index=index,id=str(i),document=dict(zip(fields,values)))
        es.indices.refresh(index=index)
        base=[dict(id=id,module="aggregate",measures=[dict(key="val",field=id,op="sum")]) for id in fields[:3]]
        m=dict(id="ratio",module="metric_formula",inputs={"收入":"income","成本":"cost","费用":"fee"},
               formula_bindings=["收入=values.val","成本=values.val","费用=values.val"],formula_expression="(收入-成本-费用)/收入")
        r=dict(id="rows",module="row_formula",formula_bindings=["数量=qty","单价=price"],formula_expression="数量*单价")
        ctx={"es_index":index,"data_profile":{"engine":"elasticsearch","field_types":{k:"float" for k in fields}}}
        out=execute_metrics(es,("ratio","rows"),[*base,m,r],ctx)
        assert out["ratio"]["value"]==pytest.approx(1/3)
        assert out["rows"]["total"]==32 and out["rows"]["excluded"]==1
        assert seen.count("income")==1 and seen.count("rows")==1
    finally:
        if es.indices.exists(index=index):
            es.indices.delete(index=index)
        es.close()


def test_plan_type_checks_row_sources_and_downstream_can_read_the_group_result():
    from terminator.api.metric_plan import validate_metric_plan
    from terminator.analysis.metrics.standalone.result_projection import project

    defined=dict(id="rows",module="row_formula",formula_bindings=["数量=qty","单价=price"],
                 formula_expression="数量*单价",formula_group_field="grp")
    downstream=dict(id="reuse",module="result_projection",inputs={"source":"rows"},row_set="groupRows",
                    key_column="group",value_column="value")
    types=dict(qty="float",price="float",grp="keyword")
    plan=validate_metric_plan([downstream,defined],list(types),types)
    assert plan["ok"] and plan["order"]==["rows","reuse"],plan
    broken=validate_metric_plan([defined],list(types),{**types,"qty":"keyword"})
    assert not broken["ok"] and "必须是数值列" in repr(broken["findings"])
    out=row_results("row_formula",defined,{"items":[dict(p1=2,p2=10,p3="甲",records=1)],
                    "complete":True,"approximate":False},{"data_profile":{"field_types":types}})
    assert project(out,"groupRows","group","value")["rows"]==[dict(key="甲",value=20)]


def test_pure_constant_formula_can_run_without_a_model_or_provider():
    from terminator.analysis.portable.runtime import local_support
    m=MetricFormula()
    local_support(m.module,{},m)
    assert m.normalize(MetricDefinition("x",m.module,params=dict(formula_expression="2×(3-1)")),{}, {})["value"]==4
