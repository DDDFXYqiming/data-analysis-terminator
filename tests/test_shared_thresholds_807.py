from __future__ import annotations

from contextlib import closing
from copy import deepcopy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from docx import Document
from openpyxl import load_workbook

from scripts.seed_shared_thresholds_sample import DOMAINS, REGIONS, RULE, parts, profile_name, seed, write_csv
from terminator.agent_core import TerminatorAgent
from terminator.analysis.result_store import ResultStore
from terminator.analysis.shared_thresholds import PURPOSE, compile_rules, plan
from terminator.api.business_rule_routes import business_rule_routes
from terminator.api.profiles_io import write_profile
from terminator.business_rules import (
    Contract, Decision, Mutation, RuleConflict, RuleExecutionScope, RuleStore, observed_rules, rule_state_revision,
)
from terminator.config.profile import metric_requirements_from_profile, read_profile
from terminator.config.settings import Settings
from terminator.data import dataset


def client(root):
    app=FastAPI()
    app.include_router(business_rule_routes(root/"profiles",root/"data"))
    return TestClient(app)


def req(api, name, verb, **body):
    base=f"/api/business-rules/{name}/shared/{verb}"
    return api.post(base,json={"rule":RULE,**body}) if verb != "targets" else api.get(base)


def preview(api, name, op, value):
    response=req(api,name,"preview",mutation={"action":"apply","decision":{
        "scope":"profile","targets":[name],"shared_test":{"op":op,"value":value}}})
    assert response.is_success,response.text
    return response.json()


def pick(x,mid="overall",key="hit"):
    row=next(a for a in x if (a["metric"],a["measure"])==(mid,key))
    return row["hits"],row["denom"],row["excluded"]


@pytest.mark.parametrize("kind",DOMAINS)
def test_true_preview_single_use_source_bound_cancel_append_and_restore(tmp_path,kind):
    name=profile_name(kind)
    location=tmp_path/"profiles"/name
    seed(location,kind)
    value=DOMAINS[kind][3]
    api=client(tmp_path)
    targets=req(api,name,"targets").json()["rules"]
    assert len(targets)==1 and targets[0]["field"]==DOMAINS[kind][1]
    first=preview(api,name,"gt",value)
    assert pick(first["before"])==pick(first["after"])==(2,5,1)
    assert req(api,name,"status").json()["active"] is None
    v1=req(api,name,"confirm",token=first["token"])
    assert v1.is_success,v1.text
    assert req(api,name,"confirm",token=first["token"]).json()==v1.json()
    candidate=preview(api,name,"gte",value)
    assert pick(candidate["before"])==(2,5,1) and pick(candidate["after"])==(4,5,1)
    assert pick(candidate["after"],"overall","baseline")==(2,5,1)
    assert candidate["unbound"]==[{"metric":"unbound","measure":"hit"}]
    assert {a["kind"] for a in candidate["references"]["overall"]}=={"正文/table","Excel"}
    # Abandon a preview entirely. No proposal can switch a confirmed version.
    preview(api,name,"lt",value)
    assert req(api,name,"status").json()["active"]["version"]==v1.json()["version"]
    v2=req(api,name,"confirm",token=candidate["token"])
    assert v2.is_success,v2.text
    active=req(api,name,"status").json()["active"]
    assert active["target"]["test"]=={"op":"gte","value":value}
    assert active["version"]==v2.json()["version"] and active["confirmedBy"] is None

    stale=preview(api,name,"lte",value)
    file=tmp_path/"append.csv"; write_csv(file,kind,append=True)
    data=parts(kind)["data"]
    assert dataset.import_local(location,data,file,replace=False,expected=1)["dataset"]["version"]==2
    assert req(api,name,"confirm",token=stale["token"]).status_code==409
    restore=req(api,name,"preview",mutation={"action":"restore","previous":v1.json()["version"]})
    assert restore.is_success,restore.text
    payload=restore.json()
    assert pick(payload["before"])==(5,6,2)
    assert pick(payload["after"])==pick(payload["before"],"overall","baseline")==pick(payload["after"],"overall","baseline")==(2,6,2)
    back=req(api,name,"confirm",token=payload["token"])
    assert back.is_success,back.text
    result=req(api,name,"status").json()["active"]
    assert result["operation"]=="restore" and result["restoredFrom"]==v1.json()["version"]
    assert result["target"]["test"]=={"op":"gt","value":value}


def test_whitelist_ticket_type_and_frozen_cache_key(tmp_path):
    kind="device"
    name=profile_name(kind)
    location=tmp_path/"profiles"/name
    seed(location,kind)
    cfg=read_profile(str(location))
    initial=plan(cfg)
    api=client(tmp_path)
    store=RuleStore(tmp_path/"data"/"business_rules.sqlite3")
    cache=ResultStore(location,cfg,metric_requirements_from_profile(cfg),Settings())
    frozen=observed_rules(location)
    old_stamp=rule_state_revision(location,frozen)
    old_key=cache.key(rule_stamp=old_stamp)
    assert old_key is not None
    sample=preview(api,name,"gte",24)
    with pytest.raises(RuleConflict,match="共享阈值"):
        store.confirm(name,sample["token"],lambda *_:"not used")
    contract=Contract(metric="dummy",shop="shop",orders="orders",min_days="lo",max_days="hi")
    with closing(store.connect()) as db:
        expected=store.version(db)
    old_ticket=store.preview(name,"ordinary",contract,"ranking","","basis",expected,Mutation(
        action="apply",decision=Decision(scope="profile",targets=[name],threshold=1)))
    assert req(api,name,"confirm",token=old_ticket).status_code==409
    complete=req(api,name,"confirm",token=sample["token"])
    assert complete.is_success,complete.text
    assert cache.key()!=old_key and cache.key(rule_stamp=old_stamp)==old_key
    updated=observed_rules(location)
    assert [s.purpose for s in updated]==[PURPOSE]
    old_metrics,_=compile_rules(cfg,initial,frozen,"")
    new_metrics,_=compile_rules(cfg,initial,updated,"")
    assert old_metrics[0]["measures"][0]["where"][-1]["op"]=="gt"
    assert new_metrics[0]["measures"][0]["where"][-1]["op"]=="gte"
    changed=deepcopy(cfg)
    changed["render"]["content_templates"]["sections"]["s"]["blocks"][0]["columns"][0]["label"]="只改表头"
    relabeled=ResultStore(location,changed,metric_requirements_from_profile(changed),Settings())
    assert relabeled.key()==cache.key()


def test_source_types_and_explicit_bindings_fail_closed():
    cfg=parts("device")
    cfg["data"]["field_types"]["wait_hours"]="keyword"
    with pytest.raises(ValueError,match="预计算标签"):
        plan(cfg)
    cfg=parts("orders")
    cfg["data"].update(engine="elasticsearch",adapter="es_legacy")
    del cfg["data"]["dataset_id"]
    with pytest.raises(ValueError,match="本地原始数值"):
        plan(cfg)
    cfg=parts("orders")
    cfg["metrics"]["metrics"][0]["measures"][0]["where"]=[{"field":"order_amount","op":"gt","value":1}]
    with pytest.raises(ValueError,match="同底集|写死"):
        plan(cfg)
    cfg=parts("orders")
    cfg["metrics"]["shared_thresholds"][0]["bindings"]*=2
    with pytest.raises(ValueError,match="多个共享阈值"):
        plan(cfg)


def test_fixed_version_requires_real_approval_and_affected_set_cannot_expand(tmp_path):
    kind="device"
    name=profile_name(kind)
    location=tmp_path/"profiles"/name
    seed(location,kind)
    api=client(tmp_path)
    one=req(api,name,"confirm",token=preview(api,name,"gt",24)["token"]).json()["version"]
    two=req(api,name,"confirm",token=preview(api,name,"gte",24)["token"]).json()["version"]
    cfg=read_profile(str(location))
    declaration=cfg["metrics"]["shared_thresholds"][0]
    frozen=next(slot for slot in declaration["bindings"] if slot["metric"]=="overall" and slot["mode"]=="baseline")
    frozen.update(mode="fixed",version=one)
    write_profile(location,{"metrics":cfg["metrics"]})
    probe=preview(api,name,"gte",24)
    assert pick(probe["after"])==(4,5,1) and pick(probe["after"],"overall","baseline")==(2,5,1)
    assert next(item for item in probe["after"] if item["measure"]=="baseline")["rule_version"]==one
    assert req(api,name,"status").json()["active"]["version"]==two

    # Adopting another following target is intentionally another review, not
    # permission to silently fan out a prior confirmed condition.
    cfg["metrics"]["metrics"][3]["measures"][0].pop("where")
    declaration["bindings"].append({"metric":"unbound","measure":"hit","denominator":"valid"})
    frozen.update(mode="baseline")
    frozen.pop("version")
    write_profile(location,{"metrics":cfg["metrics"]})
    assert req(api,name,"confirm",token=probe["token"]).status_code==409
    assert req(api,name,"status").json()["active"] is None
    assert pick(preview(api,name,"gte",24)["before"])==(2,5,1)


def test_real_formal_download_values_keep_pinned_rule_and_dataset(tmp_path):
    kind="device"
    name=profile_name(kind)
    location=tmp_path/"profiles"/name
    seed(location,kind)
    api=client(tmp_path)
    v=req(api,name,"confirm",token=preview(api,name,"gt",24)["token"]).json()["version"]
    frozen=tuple(observed_rules(location))
    op=req(api,name,"confirm",token=preview(api,name,"gte",24)["token"])
    assert op.is_success,op.text
    cfg=read_profile(str(location))
    context=RuleExecutionScope(location,"",frozen)
    agent=TerminatorAgent(Settings())
    agent.confirmed_rule_scope=context
    agent.snapshot=dataset.current(location,cfg["data"])
    files=agent.generate_report(tmp_path/"formal",profile_path=str(location))
    assert agent.last_rule_scope is not None and agent.last_rule_scope.rules==frozen
    word=Document(files["docx"])
    xlsx=load_workbook(files["ledger"])
    assert [c.text for c in word.tables[0].rows[1].cells]==["2","5","2"]
    assert list(xlsx[REGIONS].values)[-1]==("缺报",None,0,None)
    assert ("真零",0,1,0) in list(xlsx[REGIONS].values)
    note="设备工单数值阈值 > 24 小时"
    assert any(note in paragraph.text and "数据 v1" in paragraph.text for paragraph in word.paragraphs)
    col=xlsx["全量复算"]["A1"].comment.text
    assert note in col and f"v{v}" in col and "数据 v1" in col
    has_rule={(item["output"],item["version"],item.get("sourceVersion")) for item in agent.last_rule_usage}
    assert {("ledger",v,1),("docx",v,1)}<=has_rule


def test_raw_invalid_values_never_become_zero_and_existing_access_filter_is_kept(tmp_path):
    kind="device"
    name=profile_name(kind)
    location=tmp_path/"profiles"/name
    seed(location,kind)
    cfg=read_profile(str(location))
    raw=tmp_path/"invalid.csv"
    write_csv(raw,kind,invalid=True)
    with pytest.raises(ValueError):
        dataset.import_local(location,cfg["data"],raw,replace=False,expected=1)
    assert dataset.current(location,cfg["data"]).info()["version"]==1
    cfg["data"]["row_filters"]=[{"field":"area","op":"eq","value":"乙区"}]
    write_profile(location,{"data":cfg["data"]})
    probe=preview(client(tmp_path),name,"gte",24)
    assert pick(probe["before"])==(1,2,0) and pick(probe["after"])==(2,2,0)
