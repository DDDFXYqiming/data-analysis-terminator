from __future__ import annotations

import asyncio
from copy import deepcopy
from importlib import import_module
from uuid import uuid4
import json

import pytest
from httpx import ASGITransport, AsyncClient
from fastapi.testclient import TestClient

from scripts.seed_shared_thresholds_sample import DOMAINS, RULE, profile_name, seed, write_csv
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile
from terminator.data import dataset


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    api = import_module("terminator.api.app")
    monkeypatch.setattr(api,"REPO_ROOT",tmp_path)
    monkeypatch.setattr(api,"PROFILES_DIR",tmp_path/"profiles")
    drafts = {}
    for kind in DOMAINS:
        name = profile_name(kind)
        path = api.PROFILES_DIR / name
        seed(path, kind)
        cfg = read_profile(str(path))
        drafts[kind] = cfg["metrics"].pop("shared_thresholds")[0]
        write_profile(path,{"metrics":cfg["metrics"]})
    return TestClient(api.create_app()), tmp_path, drafts


def profile_detail(client,name):
    r=client.get(f"/api/profiles/{name}")
    assert r.is_success,r.text
    return r.json()


def draft(client,name,decl,replace=False):
    return {"kind":"shared-bindings","profile":name,"requestId":uuid4().hex,
            "revision":profile_detail(client,name)["revision"],"replace":replace,"declaration":decl}


def review(client,payload):
    r=client.post("/api/operations/review",json=payload)
    assert r.is_success,r.text
    return r.json()


def confirm(client,ticket,payload):
    return client.post(f"/api/operations/{ticket['id']}/confirm",
                       data={"proof":ticket["proof"],"request":json.dumps(payload)})


def active(client,name):
    r=client.post(f"/api/business-rules/{name}/shared/status",json={"rule":RULE})
    assert r.is_success,r.text
    return r.json()["active"]


@pytest.mark.parametrize("kind",DOMAINS)
def test_save_cancel_and_rebind_keep_existing_rule_version_scope(fixture,kind):
    client,root,drafts=fixture
    name=profile_name(kind)
    path=root/"profiles"/name
    declaration=deepcopy(drafts[kind])
    declaration["bindings"]=[row for row in declaration["bindings"] if row["metric"]!="months"]
    raw={f.name:f.read_bytes() for f in path.iterdir() if f.is_file()}
    rows=client.get(f"/api/business-rules/{name}/shared/targets").json()
    assert rows["rules"]==[] and set(rows["candidates"])=={declaration["field"]}
    payload=draft(client,name,declaration)
    ticket=review(client,payload)
    assert any("不是阈值命中" in line and "2 / 5" in line for line in ticket["impact"])
    cancelled=client.post(f"/api/operations/{ticket['id']}/reject",json={"proof":ticket["proof"]})
    assert cancelled.is_success and cancelled.json()["status"]=="rejected"
    assert confirm(client,ticket,payload).json()["status"]=="rejected"
    assert {f.name:f.read_bytes() for f in path.iterdir() if f.is_file()}==raw
    payload=draft(client,name,declaration)
    ticket=review(client,payload)
    result=confirm(client,ticket,payload)
    assert result.is_success and result.json()["status"]=="done",result.text
    assert confirm(client,ticket,payload).json()["status"]=="done"
    actual=profile_detail(client,name)["parts"]["metrics"]["shared_thresholds"]
    assert {v["metric"] for v in actual[0]["bindings"]}=={"overall","regions"}
    assert active(client,name) is None
    routes=f"/api/business-rules/{name}/shared/"
    p=client.post(routes+"preview",json={"rule":RULE,"mutation":{"action":"apply","decision":{
        "scope":"profile","targets":[name],"shared_test":{"op":"gte","value":declaration["baseline"]["value"]}}}})
    assert p.is_success,p.text
    r=client.post(routes+"confirm",json={"rule":RULE,"token":p.json()["token"]})
    assert r.is_success,r.text
    before_version=r.json()["version"]
    replacement=deepcopy(drafts[kind])
    next(x for x in replacement["bindings"] if x["metric"]=="regions" and x["measure"]=="hit")["mode"]="baseline"
    payload=draft(client,name,replacement,True)
    ticket=review(client,payload)
    assert any("旧批准不继承" in line for line in ticket["impact"])
    assert any("4 / 5" in line and "2 / 5" in line for line in ticket["impact"])
    assert active(client,name)["version"]==before_version
    r=confirm(client,ticket,payload)
    assert r.is_success and r.json()["status"]=="done",r.text
    assert active(client,name) is None
    assert {f.name:f.read_bytes() for f in path.iterdir() if f.is_file() and not f.name.startswith("metrics.")}=={
        f:contents for f,contents in raw.items() if not f.startswith("metrics.")}
    assert read_profile(str(path))["metrics"]["metrics"]==json.loads(raw["metrics.json"])["metrics"]


def test_wrong_profile_non_candidate_stale_data_and_write_failure(fixture,tmp_path,monkeypatch):
    client,root,drafts=fixture
    kind="device"; name=profile_name(kind); target=root/"profiles"/name
    decl=drafts[kind]
    invalid=deepcopy(decl); invalid["field"]="area"
    assert client.post("/api/operations/review",json=draft(client,name,invalid)).status_code==422
    invalid=deepcopy(decl); invalid["bindings"][0]["denominator"]="not_present"
    assert client.post("/api/operations/review",json=draft(client,name,invalid)).status_code==422
    payload=draft(client,name,decl); ticket=review(client,payload)
    foreign={**payload,"profile":profile_name("orders")}
    assert confirm(client,ticket,foreign).status_code==409
    assert "shared_thresholds" not in read_profile(str(target))["metrics"]
    payload=draft(client,name,decl); ticket=review(client,payload)
    path=tmp_path/"append-debug.csv"; write_csv(path,kind,append=True)
    dataset.import_local(target,read_profile(str(target))["data"],path,replace=False,expected=1)
    assert confirm(client,ticket,payload).status_code==409
    assert "shared_thresholds" not in read_profile(str(target))["metrics"]

    payload=draft(client,name,decl); ticket=review(client,payload)
    problem=import_module("terminator.data.revisions")
    original=problem.os.replace
    def failed(source,dest):
        if dest == target/"metrics.json":
            raise OSError("controlled file failure")
        return original(source,dest)
    monkeypatch.setattr(problem.os,"replace",failed)
    raw=(target/"metrics.json").read_bytes()
    assert confirm(client,ticket,payload).status_code==500
    assert (target/"metrics.json").read_bytes()==raw


def test_two_concurrent_receipts_do_not_partially_apply(fixture):
    client,root,drafts=fixture
    kind="device"; name=profile_name(kind)
    first=drafts[kind]
    other={**first,"id":"other_rule","label":"另一次绑定"}
    a,b=[draft(client,name,x) for x in (first,other)]
    qa,qb=[review(client,x) for x in (a,b)]
    async def parallel():
        # Share the server event loop, as with two real requests to Uvicorn;
        # independent blocking TestClient portals are not thread-safe here.
        async with AsyncClient(transport=ASGITransport(app=client.app),base_url="http://test") as web:
            task=lambda ticket,payload: web.post(
                f"/api/operations/{ticket['id']}/confirm",
                data={"proof":ticket["proof"],"request":json.dumps(payload)},
            )
            return await asyncio.wait_for(asyncio.gather(task(qa,a),task(qb,b)),timeout=10)
    left,right=asyncio.run(parallel())
    assert sorted([left.status_code,right.status_code])==[200,409],(left.text,right.text)
    rules=read_profile(str(root/"profiles"/name))["metrics"]["shared_thresholds"]
    assert len(rules)==1 and rules[0]["id"] in {RULE,"other_rule"}
    assert len(rules[0]["bindings"])==len(first["bindings"])
