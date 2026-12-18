from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.authentication import AuthCredentials, BaseUser

from terminator.api.archive_selection import select_archive
from terminator.api.profiles_io import write_profile
from terminator.api.report_es_archive_routes import es_evidence_router
from terminator.report_es_archive import Capture, POLICY, grants_for, purge_expired
from terminator.report_history import write_manifest


pytestmark = pytest.mark.skipif(os.name != "posix", reason="private evidence requires an owner-only POSIX directory")
JOB_A = "a" * 12
PROFILE_NAME = "synthetic"
ARCHIVE = "synthetic-report"
MONTH = "2026-06"
HTML = "brief.html"


class Actor(BaseUser):
    def __init__(self, identity):
        self.key = identity

    @property
    def is_authenticated(self):
        return True

    @property
    def identity(self):
        return self.key


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "profiles" / PROFILE_NAME
    d = tmp_path / "data"
    out = tmp_path / "outputs" / ARCHIVE
    for path in (p, d, out / "html"):
        path.mkdir(parents=True)
    filters = [{"field": "region", "op": "eq", "value": "north"}]
    grant = dict(access="trusted-asgi-principal", capture_principals=["writer"], read_principals=["reader"],
                 index="orders", metric="ratio", month=MONTH, order_field="job_num", date_field="day",
                 store_field="shop", status_field="state", flag_field="flag", cancelled="cancel",
                 complaint="yes", row_filters=filters, retention_hours=2, max_rows=500,
                 expires_at=(datetime.now(timezone.utc)+timedelta(hours=4)).isoformat())
    config = {
        "data": dict(engine="elasticsearch", adapter="field_pool", portable=True, es_index="orders", date_field="day",
                     target_month=MONTH, timezone="UTC", month_field="month", row_filters=filters,
                     field_types=dict(job_num="keyword",day="date",shop="keyword",state="keyword",flag="keyword",region="keyword",month="keyword")),
        "metrics": {"metrics": [dict(id="ratio",module="object_conversion",conversion_object_field="job_num",
                                    conversion_month_field="day",base_field="state",base_op="ne",base_value="cancel",
                                    conversion_field="flag",conversion_op="eq",conversion_value="yes")]},
        "report": {"title":"Fixture","outputs":{"html":[{"key":"index","filename":HTML}]},
                   "chapters": [{"id":"one","number":1,"title":"Summary","sections":[
                       {"id":"rate","title":"Rate","renderer":"table_section","metrics":["ratio"]}]}]},
        "render": {"content_templates":{"sections":{"rate":{"blocks":[{"type":"template","metric":"ratio","text":"{rate}%"}]}}}},
    }
    write_profile(p,config)
    html=out/"html"/HTML
    html.write_text("<p>50.00%</p>")
    write_manifest(out, profile=PROFILE_NAME, outputs={"index":html}, extra={"job_id":JOB_A,"engine":"elasticsearch","mock":False})
    return p,d,out,html,grant,config


def _policy(d, grant):
    (d/"table_access.json").write_text(json.dumps({PROFILE_NAME:{POLICY:grant}}))


def test_capture_requires_explicit_bounded_principal_and_report(tmp_path, project):
    p,d,_,_,grant,config = project
    assert Capture.prepare(p,d,config,"orders",None,None,"writer") is None
    _policy(d, {k:v for k,v in grant.items() if k!="retention_hours"})
    assert Capture.prepare(p,d,config,"orders",None,None,"writer") is None
    prior = {**grant, "month":"2026-05"}
    _policy(d, {"grants":[grant,prior]})
    assert len(grants_for(p,d))==2
    assert Capture.prepare(p,d,config,"orders",None,None,None) is None
    assert Capture.prepare(p,d,config,"orders",None,None,"reader") is None
    assert Capture.prepare(p,d,config,"wrong",None,None,"writer") is None
    assert Capture.prepare(p,d,config,"orders","2026-06-02","2026-06-30","writer") is None
    good=Capture.prepare(p,d,config,"orders",None,None,"writer")
    assert good.html_keys=={"index"}
    box=d/"private-es-archive-orders"
    assert box.stat().st_mode & 0o777==0o700
    _policy(d,{**grant,"capture_principals":["other"]})
    assert not good.current()
    assert not list(box.iterdir())


def test_saved_proof_checks_exact_file_current_reader_and_expiry(project):
    p,d,out,html,g,cfg=project
    _policy(d,g)
    capture=Capture.prepare(p,d,cfg,"orders",None,None,"writer")
    capture.proof={"base":2,"complaints":1,"rows":[["proof-A","2026-06-02","shop-A",False,True],
             ["proof-B","2026-06-03","shop-B",False,False],["cancel","2026-06-03","shop-B",True,False]]}
    capture.save(JOB_A,out,{"index":html},time.time())
    private=d/"private-es-archive-orders"/(JOB_A+".json")
    assert private.is_file() and private.stat().st_mode & 0o777==0o600
    app=FastAPI()
    app.include_router(es_evidence_router(p.parent,out.parent,d))
    async def trusted_app(scope,receive,send):
        if scope.get("type")=="http":
            token=dict(scope["headers"]).get(b"authorization")
            if token in (b"reader-test",b"writer-test",b"unknown-test"):
                name={b"reader-test":"reader",b"writer-test":"writer",b"unknown-test":"foreign"}[token]
                scope["user"]=Actor(name)
                scope["auth"]=AuthCredentials(["dat:archive-orders:read"] if token!=b"writer-test" else ["dat:archive-orders:capture"])
        await app(scope,receive,send)
    query=dict(archive=ARCHIVE,filename=HTML,version=select_archive(out.parent,PROFILE_NAME,ARCHIVE,"html",HTML)[0].version)
    route=f"/api/profiles/{PROFILE_NAME}/archive-order-evidence"
    with TestClient(trusted_app) as client:
        headers={"Authorization":"reader-test"}
        summary=client.get(route,params=query,headers=headers)
        assert summary.json()["points"][0]=={"store":"","base":2,"complaints":1,"rate":"50.00"}
        assert summary.headers["cache-control"]=="no-store" and "proof-A" not in summary.text
        assert client.post(route+"/orders",params=query,headers={"X-Forwarded-User":"reader"},json={}).status_code==403
        assert client.post(route+"/orders",params=query,headers={"Authorization":"writer-test"},json={}).status_code==403
        assert client.post(route+"/orders",params=query,headers={"Authorization":"unknown-test"},json={}).status_code==403
        details=client.post(route+"/orders",params=query,headers=headers,json={"store":"shop-A","cohort":"complaints"}).json()
        assert details["rows"]==[{"order":"proof-A","day":"2026-06-02","store":"shop-A","cancelled":False,"complaint":True}]
        assert client.post(route+"/orders",params={**query,"version":"9"*64},headers=headers,json={}).status_code==409
        _policy(d, {**g,"read_principals":["other"]})
        assert client.post(route+"/orders",params=query,headers=headers,json={}).status_code==403
        _policy(d,g)
        body=json.loads(private.read_text())
        body["expires"]=time.time()-1
        private.write_text(json.dumps(body))
        assert client.get(route,params=query,headers=headers).json()["status"]=="expired"
        assert client.post(route+"/orders",params=query,headers=headers,json={}).status_code==410
        assert purge_expired(d)==1 and not private.exists() and html.is_file()
        assert client.get(route,params=query,headers=headers).json()["status"]=="not_retained"


def test_queued_generation_keeps_trusted_identity_out_of_job_storage(monkeypatch, project):
    import importlib
    api = importlib.import_module("terminator.api.app")
    from terminator import business_rules
    p,d,_,_,_,_=project
    work = []
    passed = []
    sentinel = "trusted-only-subject"

    class Queue:
        def submit(self, callback):
            work.append(callback)

    monkeypatch.setattr(api, "PROFILES_DIR", p.parent)
    monkeypatch.setattr(api, "REPO_ROOT", d.parent)
    monkeypatch.setattr(api, "_jobs", {})
    monkeypatch.setattr(api, "_execd", Queue())
    monkeypatch.setattr(api, "_profile_config_snapshot", lambda *_: {"business_rules":("",0,0,"same")})
    monkeypatch.setattr(api, "_job_staleness", lambda *_: (False,None))
    monkeypatch.setattr(business_rules, "observed_rules", lambda *_: ())
    monkeypatch.setattr(business_rules, "rule_state_revision", lambda *_: "same")
    monkeypatch.setattr(api, "_run_report_job", lambda *args, **kw: passed.append((args,kw)))
    native=api.create_app()

    async def auth_app(scope, receive, send):
        if scope.get("type")=="http" and dict(scope["headers"]).get(b"authorization")==b"trusted-test":
            scope["user"]=Actor(sentinel)
            scope["auth"]=AuthCredentials(["dat:archive-orders:capture"])
        await native(scope,receive,send)

    with TestClient(auth_app) as client:
        headers={"Authorization":"trusted-test"}
        queued=client.post("/api/reports/run",headers=headers,json={"profile":PROFILE_NAME})
        assert queued.status_code==200,queued.text
        job=queued.json()["jobId"]
        assert sentinel not in repr(api._jobs[job])
        assert not any("principal" in key.lower() for key in api._jobs[job])
        assert sentinel not in client.get(f"/api/reports/jobs/{job}").text
        assert sentinel not in client.get("/api/reports/jobs",params={"profile":PROFILE_NAME}).text
        work.pop(0)()
        assert passed.pop()[1] == {"order_principal":sentinel}
        queued=client.post("/api/reports/run",headers={"X-Forwarded-User":sentinel},json={"profile":PROFILE_NAME})
        assert queued.status_code==200,queued.text
        work.pop(0)()
        assert passed.pop()[1] == {}
