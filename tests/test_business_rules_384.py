import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api.business_rule_routes import business_rule_routes
from terminator.business_rules import period_of
from terminator.data import dataset

pytest.importorskip("duckdb")
CONTRACT=dict(metric="shops",shop="store",orders="orders",min_days="days_min",max_days="days_max")
SCHEMA={"store":"keyword","order":"keyword","days":"integer","day":"date","status":"keyword"}
METRIC=dict(id="shops",module="aggregate",dimensions=[dict(key="store",field="store")],
    measures=[dict(key="orders",op="distinct",field="order"),dict(key="days_min",op="min",field="days",precision=0),
              dict(key="days_max",op="max",field="days",precision=0)],
    sort=[dict(key="orders",order="desc")])
SHOPS=[("松桥",3180,62),("东港",2750,58),("海岸",2260,18),("青岚",1810,63)]


def profile(root,name,month="202606",missing=False,declare=False,batch=False):
    p=root/"profiles"/name
    p.mkdir(parents=True)
    fields={**SCHEMA,**({"month":"integer"} if declare else {}),**({"region":"keyword"} if batch else {})}
    d=dict(engine="duckdb",adapter="field_pool",field_types=fields,dataset_id=dataset.new_id(),
           required_fields=["store","order","days","day","status"], date_field="day",
           timezone="UTC",business_rule_operating_units={"days":"days"},row_filters=[dict(field="status",op="ne",value="取消")])
    if declare:
        d.update(target_month=int(month),month_field="month")
    if batch:
        assert declare
        org=[dict(id="hq",kind="headquarters",label="总部"),
             dict(id="east",kind="region",value="E",parent="hq",label="东区"),
             dict(id="west",kind="region",value="W",parent="hq",label="西区")]
        for j,(shop,_,_) in enumerate(SHOPS):
            org.append(dict(id=f"s{j}",kind="store",value=shop,parent="east" if j<2 else "west",label=shop))
        d["batch_delivery"]=dict(region_field="region",store_field="store",formats=["html","docx","xlsx"],
            allowed=[row["id"] for row in org],recipients=org,roles=[dict(id="director",kind="headquarters",
                blocks=[dict(id="rank",metric="shops",type="table")],formats=["html","docx","xlsx"]),
                dict(id="regional",kind="region",blocks=[dict(id="rank",metric="shops",type="table")],
                formats=["html","docx","xlsx"])])
    columns=[{"key":key,"label":label} for key,label in (("store","门店"),("orders","有效订单"),("days_min","营业天数"))]
    report={"title":name,"chapters":[{"id":"report","number":1,"title":"月报","sections":[
        {"id":"rank","title":"门店正式榜单","renderer":"table_section","metrics":["shops"]}]}],
        "outputs":{"markdown":[{"key":"report","filename":"rule-report.md"}],
            "html":[{"key":"index","filename":"index.html"}],"docx":[{"key":"word","filename":"rule-report.docx"}]}}
    render={"content_templates":{"sections":{"rank":{"blocks":[{"type":"table","metric":"shops","rows":"items","columns":columns}]}}}}
    for part,value in dict(data=d,metrics={"metrics":[METRIC]},report=report,render=render).items():
        (p/(part+".json")).write_text(json.dumps(value),encoding="utf-8")
    def rows():
        y,m=int(month[:4]),int(month[4:])
        from datetime import date
        return (10020, (dict(store=shop,order=f"{j}-{i}",days=None if missing and j==2 and i==1 else days,day=date(y,m,14),
                          status="有效" if i<n else "取消",month=int(month),region="E" if j<2 else "W") for j,(shop,n,days) in enumerate(SHOPS) for i in range(n+5)))
    dataset.publish_rows(p,d,fields,rows,replace=True)
    return p,d,rows


def test_actual_scoped_ranking_and_explicit_lifecycle(tmp_path):
    path,d,rows=profile(tmp_path,"month_case")
    profile(tmp_path,"not_granted")
    app=FastAPI(); app.include_router(business_rule_routes(tmp_path/"profiles",tmp_path/"policy"))
    http=TestClient(app)
    base="/api/business-rules/month_case"
    req={"contract":CONTRACT,"start":"2026-06-01","end":"2026-06-30"}
    def post(s,p):return http.post(base+s,json={**req,**p})
    def preview(scope,days,targets=None):
        result=post("/preview",{"mutation":{"action":"apply","decision":{"scope":scope,"threshold":days,"targets":targets or ["month_case"]}}})
        return result
    def confirm(r):
        assert r.is_success,r.text
        return post("/confirm",{"token":r.json()["token"]})
    def ranks(result,when="after"):
        return [(x["row"]["store"],x["rank"],x["status"]) for x in result.json()["impact"]["month_case"][when]["rows"]]
    stale=preview("profile",30)
    assert stale.is_success,stale.text
    assert post("/status",{}).json()["history"]==[]
    assert ranks(stale)==[("松桥",1,"ranked"),("东港",2,"ranked"),("青岚",3,"ranked"),("海岸",None,"new")]
    assert stale.json()["impact"]["month_case"]["after"]["total_orders"]==10000
    old=confirm(stale); assert old.is_success,old.text
    assert confirm(stale).json()["version"]==old.json()["version"]
    expired=preview("once",14)
    assert ranks(expired)[2]==("海岸",3,"ranked")
    assert confirm(expired).json()["scope"]=="once"
    assert post("/status",{}).json()["active"]["threshold"]==14
    future=http.post(base+"/status",json={**req,"start":"2026-07-01","end":"2026-07-31"})
    assert future.json()["active"]["threshold"]==30
    unauthorized=preview("general",30,["month_case","not_granted"])
    assert unauthorized.status_code==403 and "not_granted" not in unauthorized.text
    cancel=post("/preview",{"mutation":{"action":"disable","previous":2}})
    assert ranks(cancel)[-1]==("海岸",None,"new")
    assert confirm(cancel).is_success
    stopped=post("/preview",{"mutation":{"action":"disable","previous":1}})
    assert ranks(stopped)[2]==("海岸",3,"ranked")
    assert confirm(stopped).is_success and post("/status",{}).json()["active"] is None
    restoring=post("/preview",{"mutation":{"action":"restore","previous":1}})
    assert ranks(restoring)[-1]==("海岸",None,"new")
    assert confirm(restoring).is_success
    drift=preview("once",18)
    dataset.publish_rows(path,d,SCHEMA,rows,replace=True)
    assert confirm(drift).status_code==409


def test_partial_missing_is_not_new_or_a_false_rank(tmp_path):
    profile(tmp_path,"partial_missing",missing=True)
    app=FastAPI(); app.include_router(business_rule_routes(tmp_path/"profiles",tmp_path/"policy"))
    http=TestClient(app)
    rec=http.post("/api/business-rules/partial_missing/preview",json={"contract":CONTRACT,
        "mutation":{"action":"apply","decision":{"scope":"profile","threshold":30,"targets":["partial_missing"]}}})
    assert rec.is_success,rec.text
    actual=rec.json()["impact"]["partial_missing"]["after"]
    assert actual["total_orders"]==10000 and actual["new"]==0 and actual["missing"]==1
    assert actual["rows"][-1]["row"]["store"]=="海岸" and actual["rows"][-1]["status"]=="missing"


def test_full_month_is_required_for_single_period():
    assert period_of({},"2026-06-01","2026-06-30")=="2026-06"
    assert period_of({},"2026-06-02","2026-06-30")==""
    assert period_of({"target_month":202607},"2026-06-01","2026-06-30")==""


def test_agent_and_cache_keep_raw_results_and_follow_only_current_rule(tmp_path):
    from terminator.agent_core import TerminatorAgent
    from terminator.api.preview_cache import config_fingerprint
    path,_,_=profile(tmp_path,"end_to_end",declare=True)
    app=FastAPI(); app.include_router(business_rule_routes(tmp_path/"profiles",tmp_path/"data"))
    http=TestClient(app)
    base="/api/business-rules/end_to_end"
    assert http.get(base+"/targets").json()["targets"][0]["contract"]==CONTRACT
    agent=TerminatorAgent()
    raw=agent.analyze(profile_path=str(path),skip_llm=True).metric_results["shops"]
    version=config_fingerprint(path)
    assert [r["store"] for r in raw["items"]]==["松桥","东港","海岸","青岚"]
    assert "businessRanking" not in raw
    for scope,days in [("profile",30),("once",14)]:
        proposal=http.post(base+"/preview",json={"contract":CONTRACT,
            "mutation":{"action":"apply","decision":{"scope":scope,"threshold":days,"targets":["end_to_end"]}}})
        assert proposal.is_success,proposal.text
        accepted=http.post(base+"/confirm",json={"contract":CONTRACT,"token":proposal.json()["token"]})
        assert accepted.is_success,accepted.text
        output=agent.analyze(profile_path=str(path),skip_llm=True).metric_results["shops"]
        assert {k:val for k,val in output.items() if k!="businessRanking"}==raw
        rank=output["businessRanking"]
        assert rank["total_orders"]==10000 and rank["period"]=="2026-06" and rank["threshold"]==days
        assert rank["rule_version"]==accepted.json()["version"]
        assert config_fingerprint(path)!=version
        version=config_fingerprint(path)


def test_only_native_rank_view_gets_the_confirmed_presentation():
    from terminator.business_rules import ranking_table
    ranked={"items":[{"store":"松桥","orders":2},{"store":"海岸","orders":1}],
            "businessRanking":{"rows":[{"row":{"store":"松桥","orders":2},"rank":1,"status":"ranked"},
                                        {"row":{"store":"海岸","orders":1},"rank":None,"status":"new"}],
                "rule_version":3,"period":"2026-06","threshold":30,"new":1,"missing":0,
                "total_orders":3,"store_key":"store","orders_key":"orders"}}
    visible=ranking_table(ranked,{"columns":[{"key":"store"},{"key":"orders"}]})
    assert visible["rows"][0]["rule_rank"]==1
    assert visible["rows"][1]["rule_rank"]=="新店单列"
    assert "有效订单 3" in visible["note"] and "rule_rank" not in ranked["items"][0]
    assert ranking_table(ranked,{"rows":"另一个明细"}) is None
    assert ranking_table(ranked,{"columns":[{"key":"orders"}]}) is None
    assert ranking_table(ranked,{"detail_fields":["order"]}) is None
    assert ranking_table(ranked,{"row_filter":{"key":"orders","op":"gt","value":2}}) is None


def test_rule_in_real_scoped_batch_files_and_revoked_review_ticket(tmp_path):
    from io import BytesIO
    from docx import Document
    from openpyxl import load_workbook
    from terminator.api.batch_delivery import batch_router
    profile(tmp_path,"scoped_reports",declare=True,batch=True)
    app=FastAPI()
    app.include_router(business_rule_routes(tmp_path/"profiles",tmp_path/"data"))
    app.include_router(batch_router(tmp_path/"profiles",tmp_path/"batches"))
    http=TestClient(app)
    rule="/api/business-rules/scoped_reports"
    batch="/api/batch-reports/scoped_reports"
    def adopt(scope,days):
        rec=http.post(rule+"/preview",json={"contract":CONTRACT,"mutation":{"action":"apply",
            "decision":{"scope":scope,"threshold":days,"targets":["scoped_reports"]}}})
        assert rec.is_success,rec.text
        result=http.post(rule+"/confirm",json={"contract":CONTRACT,"token":rec.json()["token"]})
        assert result.is_success,result.text
        return result.json()["version"]
    def review():
        result=http.post(batch+"/review",json={"roles":["director","regional"],"scope":["hq"]})
        assert result.is_success,result.text
        plan=result.json()
        assert plan["blockers"]==0,plan
        return plan
    v1=adopt("profile",30)
    fixed=review()
    west=next(x for x in fixed["entries"] if x["objectId"]=="west")
    east=next(x for x in fixed["entries"] if x["objectId"]=="east")
    company=next(x for x in fixed["entries"] if x["objectId"]=="hq")
    assert [west["rows"],east["rows"],company["rows"]]==[4070,5930,10000]
    assert [row[:3] for row in west["blocks"][0]["rows"]]==[["1","青岚","1810"],["新店单列","海岸","2260"]]
    assert all("海岸" not in row for row in east["blocks"][0]["rows"])
    assert fixed["basis"]["businessRuleVersions"]==[v1]
    delivered=http.post(batch+"/confirm",json={"token":fixed["token"]})
    assert delivered.is_success,delivered.text
    downloads={}
    for f in delivered.json()["files"]:
        if f["objectId"]!="west":continue
        link=batch+"/"+fixed["token"]+"/files/"+f["name"]
        response=http.get(link)
        assert response.is_success,response.text
        downloads[f["format"]]=(link,response.content)
    html=downloads["html"][1].decode()
    assert "有效订单 4,070" in html and "新店单列" in html and "东港" not in html and "5,930" not in html
    doc=Document(BytesIO(downloads["docx"][1]))
    assert any("有效订单 4,070" in p.text for p in doc.paragraphs)
    assert [c.text for c in doc.tables[0].rows[2].cells][:3]==["新店单列","海岸","2260"]
    xlsx=load_workbook(BytesIO(downloads["xlsx"][1]),data_only=True)
    assert xlsx["内容-1"]["C4"].value==2260 and xlsx["内容-1"]["C4"].data_type=="n"
    stale=review()
    v2=adopt("once",14)
    assert http.post(batch+"/confirm",json={"token":stale["token"]}).status_code==409
    current=review()
    assert current["basis"]["businessRuleVersions"]==[v2]
    assert next(x for x in current["entries"] if x["objectId"]=="west")["blocks"][0]["rows"][0][:3]==["1","海岸","2260"]
    assert all(http.get(link).content==captured for link,captured in downloads.values())


def test_general_rule_previews_effective_local_override_and_live_authorization(tmp_path):
    from terminator.agent_core import TerminatorAgent
    profile(tmp_path,"owner_shop",declare=True)
    other,_,_=profile(tmp_path,"second_shop",declare=True)
    profile(tmp_path,"hidden_shop",declare=True)
    app=FastAPI(); app.include_router(business_rule_routes(tmp_path/"profiles",tmp_path/"data"))
    http=TestClient(app)
    policy=tmp_path/"data"/"business_rule_edit_scope.json"
    policy.parent.mkdir(exist_ok=True)
    policy.write_text(json.dumps({"owner_shop":["second_shop"]}))
    def declare(name,scope,days,names):
        base="/api/business-rules/"+name
        proposal=http.post(base+"/preview",json={"contract":CONTRACT,
              "mutation":{"action":"apply","decision":{"scope":scope,"threshold":days,"targets":names}}})
        assert proposal.is_success,proposal.text
        return base,proposal.json()
    def confirm(base,preview):
        result=http.post(base+"/confirm",json={"contract":CONTRACT,"token":preview["token"]})
        assert result.is_success,result.text
    base,persist=declare("owner_shop","profile",14,["owner_shop"]);confirm(base,persist)
    base,general=declare("owner_shop","general",30,["owner_shop","second_shop"])
    assert general["impact"]["owner_shop"]["overridden"] is True
    assert general["impact"]["owner_shop"]["after"]["threshold"]==14
    assert general["impact"]["second_shop"]["after"]["threshold"]==30
    before=http.get(base+"/targets").json()
    assert before["targets"][0]["compatible_profiles"]==["second_shop"]
    assert "hidden_shop" not in str(before)
    confirm(base,general)
    agent=TerminatorAgent()
    assert agent.analyze(profile_path=str(other),skip_llm=True).metric_results["shops"]["businessRanking"]["threshold"]==30
    pending_base,pending=declare("owner_shop","general",18,["owner_shop","second_shop"])
    policy.write_text("{}")
    rejected=http.post(pending_base+"/confirm",json={"contract":CONTRACT,"token":pending["token"]})
    assert rejected.status_code==403
    assert "businessRanking" not in agent.analyze(profile_path=str(other),skip_llm=True).metric_results["shops"]
    assert http.post("/api/business-rules/second_shop/status",json={"contract":CONTRACT}).json()["active"] is None


def test_exception_uses_real_same_order_scope_and_never_marks_done(tmp_path):
    from contextlib import closing
    from terminator.analysis.portable.definition import AnalysisSpec
    from terminator.analysis.portable.duckdb import execute
    from terminator.analysis.portable.query import bind
    from terminator.business_rules import Contract, exact_ranking_inputs, operating_day_basis
    from terminator.business_rule_review import ExceptionCriterion, store_exception_checks
    def check(name,missing):
        p,data,_=profile(tmp_path,name,missing=missing)
        snap=dataset.current(p,data)
        contract=Contract(**CONTRACT)
        query=bind(AnalysisSpec.model_validate({k:v for k,v in METRIC.items() if k not in {"id","module"}}),{"data_profile":data})
        with closing(dataset.connect(snap.path)) as conn:
            _,grouped,total=exact_ranking_inputs(contract,query,lambda q,m:execute(q,m,snap,connection=conn),units=operating_day_basis(p,data))
        opts=dict(rule_version=3,month="2026-06",location="门店正式榜单")
        spec=ExceptionCriterion(days_below=30,orders_above=2000)
        result=store_exception_checks(spec,contract,grouped,total,**opts)
        assert store_exception_checks(spec,contract,grouped,total,**opts)==result
        assert store_exception_checks(spec,contract,grouped,total,**{**opts,"rule_version":4})[0].id!=result[0].id
        assert total==10000 and len(result)==1 and result[0].title.startswith("海岸")
        return result[0]
    normal=check("rule_hit",False)
    assert "18 天、有效订单 2,260" in normal.reference
    assert normal.kind=="suggested" and normal.patch is None and not normal.disclosure
    missing=check("rule_missing",True)
    assert "无法核实" in missing.title and missing.disclosure


def test_terminology_applies_only_to_protected_new_scope_and_review_is_separate():
    from terminator.business_rule_review import TerminologyCriterion, NarrativeSegment, approved_narrative
    rule=TerminologyCriterion(source="客诉率",preferred="订单投诉率",section="monthly")
    source=[NarrativeSegment(kind="generated_summary",text="新摘要客诉率 2.31%；原件写“客诉率”且 `客诉率`。流程必然见效。"),
            NarrativeSegment(kind="human",text="人工：客诉率 2.35%，待观察。"),
            NarrativeSegment(kind="evidence",text="客诉率 231/10,000")]
    args=dict(section="monthly",segments=source,generated=True,causal_evidence=False,rule_version=3,period="2026-06")
    revised,items=approved_narrative(rule,**args)
    assert revised[0].text=="新摘要订单投诉率 2.31%；原件写“客诉率”且 `客诉率`。流程必然见效。"
    assert revised[1:]==source[1:] and len(items)==1 and items[0].patch is None
    missed,waiting=approved_narrative(rule,**{**args,"generated":False})
    assert missed==source and "未改写" in waiting[0].detail
    assert approved_narrative(rule,**{**args,"section":"other"})==(source,[])


def test_confirmed_exception_adds_one_unresolved_delivery_item_without_changing_rank(tmp_path):
    from terminator.business_rule_review import exception_checks_for_report
    from terminator.business_rules import observed_rules
    from terminator.config.profile import read_profile
    path,data,_=profile(tmp_path,"exception_review",declare=True)
    app=FastAPI(); app.include_router(business_rule_routes(tmp_path/"profiles",tmp_path/"data"))
    http=TestClient(app)
    base="/api/business-rules/exception_review"
    check={"contract":CONTRACT,"purpose":"exception"}
    preview=http.post(base+"/preview",json={**check,"mutation":{"action":"apply","decision":{
        "scope":"profile","threshold":30,"orders_above":2000,"targets":["exception_review"]}}})
    assert preview.is_success,preview.text
    view=preview.json()["impact"]["exception_review"]
    assert view["before"]==view["after"] and len(view["alerts"])==1 and "海岸" in view["alerts"][0]["title"]
    assert not observed_rules(path)
    confirm=http.post(base+"/confirm",json={**check,"token":preview.json()["token"]})
    assert confirm.is_success,confirm.text
    snapshot=dataset.current(path,data)
    parts=read_profile(str(path))
    items=exception_checks_for_report(parts,snapshot,"2026-06",observed_rules(path),profile=path)
    assert len(items)==1 and items[0].id==view["alerts"][0]["id"] and items[0].kind=="suggested"
    assert items==exception_checks_for_report(parts,snapshot,"2026-06",observed_rules(path),profile=path)


def test_terminology_confirmed_versions_only_apply_to_fresh_validation(tmp_path):
    from terminator.business_rules import RuleExecutionScope, observed_rules
    from terminator.config.schema import ReportData
    from terminator.narrative.builder import generate_narratives
    p,_,_=profile(tmp_path,"narrative_version",declare=True)
    (p/"narrative.json").write_text(json.dumps({"chapters":{"monthly":{"prompt_path":"summary.prompt","fallback_path":"summary.old"}}}))
    (p/"summary.prompt").write_text("本期模型摘要",encoding="utf-8")
    (p/"summary.old").write_text("人工归档原话：客诉率 2.35%。",encoding="utf-8")
    app=FastAPI();app.include_router(business_rule_routes(tmp_path/"profiles",tmp_path/"data"))
    http=TestClient(app)
    url="/api/business-rules/narrative_version/terminology"
    target={"contract":{"section":"monthly"}}
    sample="本期客诉率 2.31%。原话：“客诉率”不能改。"
    draft=http.post(url+"/preview",json={**target,"sample":sample,"mutation":{"action":"apply","decision":{
        "scope":"profile","targets":["narrative_version"],
        "terminology":{"section":"monthly","source":"客诉率","preferred":"订单投诉率"}}}})
    assert draft.is_success,draft.text
    assert draft.json()["after"]=="本期订单投诉率 2.31%。原话：“客诉率”不能改。"
    assert not observed_rules(p)
    approved=http.post(url+"/confirm",json={**target,"token":draft.json()["token"]})
    assert approved.is_success,approved.text
    scope=RuleExecutionScope(p,"2026-06",tuple(observed_rules(p)))
    # No external model; simulated engine verifies fresh vs retained provenance.
    class SimulatedModel:
        def chat(self,*_a,**_k):return sample+" 因此流程必然见效。"
    ready=[]
    new=generate_narratives(ReportData(),str(p),SimulatedModel(),business_scope=scope,business_review=ready)
    assert "本期订单投诉率 2.31%" in new["monthly"] and "原话：“客诉率”" in new["monthly"]
    assert len(ready)==1 and "因果" in ready[0].detail
    checks=[]
    old=generate_narratives(ReportData(),str(p),None,business_scope=scope,business_review=checks)
    assert old["monthly"]=="人工归档原话：客诉率 2.35%。" and len(checks)==1
    paused=http.post(url+"/preview",json={**target,"sample":sample,"mutation":{"action":"disable","previous":1}})
    assert paused.is_success,paused.text
    assert http.post(url+"/confirm",json={**target,"token":paused.json()["token"]}).is_success
    disabled=RuleExecutionScope(p,"2026-06",tuple(observed_rules(p)))
    assert generate_narratives(ReportData(),str(p),SimulatedModel(),business_scope=disabled)["monthly"].startswith("本期客诉率 2.31%")


def test_hours_and_undeclared_units_cannot_act_and_revocation_covers_deliveries(tmp_path):
    from terminator.agent_core import TerminatorAgent
    from terminator.api.batch_delivery import batch_router
    from terminator.business_rule_review import exception_checks_for_report
    from terminator.business_rules import OPERATING_UNIT_REQUIRED, observed_rules, rule_revision
    from terminator.config.profile import read_profile

    target,settings,load=profile(tmp_path,"unit_case",declare=True,batch=True)
    source=target/"data.json"
    cfg=target/"metrics.json"
    svc=FastAPI()
    svc.include_router(business_rule_routes(tmp_path/"profiles",tmp_path/"data"))
    svc.include_router(batch_router(tmp_path/"profiles",tmp_path/"file-output"))
    http=TestClient(svc)
    route="/api/business-rules/unit_case"
    batch="/api/batch-reports/unit_case"
    picks={"roles":["regional"],"scope":["west"]}
    def issue(purpose="ranking"):
        decision={"scope":"profile","threshold":30,"targets":["unit_case"]}
        if purpose=="exception":
            decision["orders_above"]=2000
        return http.post(route+"/preview",json={"contract":CONTRACT,"purpose":purpose,
                    "mutation":{"action":"apply","decision":decision}})
    def confirm(receipt,purpose="ranking"):
        assert receipt.is_success,receipt.text
        return http.post(route+"/confirm",json={"contract":CONTRACT,"purpose":purpose,"token":receipt.json()["token"]})
    assert confirm(issue()).is_success
    assert confirm(issue("exception"),"exception").is_success
    before=http.post(batch+"/review",json=picks)
    assert before.is_success and before.json()["token"],before.text
    exact_before=rule_revision(target)
    pending=issue()
    assert pending.is_success
    # Prime the actual agent profile cache; direct policy changes still take effect.
    assert TerminatorAgent().analyze(profile_path=str(target),skip_llm=True).metric_results["shops"]["businessRanking"]["threshold"]==30
    # Explicit retraction invalidates old rendered decisions and all held previews.
    source.write_text(json.dumps({**settings,"business_rule_operating_units":{}}))
    assert rule_revision(target)!=exact_before
    assert confirm(pending).status_code==409
    assert http.post(batch+"/confirm",json={"token":before.json()["token"]}).status_code==409
    result=TerminatorAgent().analyze(profile_path=str(target),skip_llm=True).metric_results["shops"]
    assert result["businessRanking"]=={"review":OPERATING_UNIT_REQUIRED}
    assert next(x["orders"] for x in result["items"] if x["store"]=="海岸")==2260
    actual=exception_checks_for_report(read_profile(str(target)),dataset.current(target,settings),"2026-06",observed_rules(target),profile=target)
    assert len(actual)==1 and actual[0].detail==OPERATING_UNIT_REQUIRED
    blocked=http.post(batch+"/review",json=picks).json()
    assert not blocked.get("token") and OPERATING_UNIT_REQUIRED in json.dumps(blocked,ensure_ascii=False)

    # Distinct, plausibly sized real integers explicitly recorded as hours do not become days.
    fields={k:v for k,v in settings["field_types"].items() if k!="days"}
    fields["operating_hours"]="integer"
    settings.update(field_types=fields,required_fields=["operating_hours" if x=="days" else x for x in settings["required_fields"]])
    metrics=json.loads(cfg.read_text())
    for item in metrics["metrics"][0]["measures"]:
        if item["field"]=="days":
            item["field"]="operating_hours"
    cfg.write_text(json.dumps(metrics))
    size,original=load()
    rows=[{**{k:v for k,v in row.items() if k!="days"},"operating_hours":row["days"]} for row in original]
    dataset.publish_rows(target,settings,fields,lambda:(size,iter(rows)),replace=True,expected=1)
    for declared in (None,{"operating_hours":"hours"}):
        config={**settings,"business_rule_operating_units":declared}
        if declared is None:
            del config["business_rule_operating_units"]
        source.write_text(json.dumps(config))
        result=http.get(route+"/targets").json()
        assert not result["targets"] and result["reason"]==OPERATING_UNIT_REQUIRED
        assert issue().status_code==422
        assert issue("exception").status_code==422


def test_only_an_audited_legacy_archive_can_supply_implicit_day_semantics(tmp_path):
    from hashlib import sha256
    from sqlite3 import connect
    from terminator.business_rules import operating_day_basis

    draft="b"*32
    name="history_"+sha256(draft.encode()).hexdigest()[:16]
    target=tmp_path/"profiles"/name
    target.mkdir(parents=True)
    home=tmp_path/"data"/"report_reviews"
    home.mkdir(parents=True)
    data={"history_origin":draft,"field_aliases":{"原表天数":"operating_days"}}
    assert not operating_day_basis(target,data).accepts("history_store_ranking","operating_days")
    with connect(home/"reviews.sqlite3") as db:
        db.execute("CREATE TABLE review_handoffs (draft,profile)")
        db.execute("CREATE TABLE archive_reviews (draft)")
        db.execute("CREATE TABLE review_store_trials (draft,payload)")
        db.execute("INSERT INTO review_handoffs VALUES (?,?)",(draft,name))
        db.execute("INSERT INTO archive_reviews VALUES (?)",(draft,))
        review={"config":{"mapping":{"days":"原表天数"}},"adopted":"computed"}
        db.execute("INSERT INTO review_store_trials VALUES (?,?)",(draft,json.dumps(review)))
    days=operating_day_basis(target,data)
    assert days.accepts("history_store_ranking","operating_days")
    assert not days.accepts("different_metric","operating_days")
    assert not operating_day_basis(target,{**data,"field_aliases":{"原表天数":"hours"}}).accepts("history_store_ranking","operating_days")
    assert not operating_day_basis(target,{**data,"business_rule_operating_units":{}}).accepts("history_store_ranking","operating_days")
