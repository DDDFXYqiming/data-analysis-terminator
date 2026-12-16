from copy import deepcopy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api import batch_delivery as delivered
from terminator.data import dataset


def fixture(tmp_path, monkeypatch):
    profile=tmp_path/"profiles"/"shop"
    profile.mkdir(parents=True)
    d={"engine":"duckdb","dataset_id":dataset.new_id(),"field_types":
       {"region":"keyword","shop":"keyword","order":"integer","amount":"integer"},
       "batch_delivery":{"region_field":"region","store_field":"shop","formats":["html","xlsx"],"allowed":["hq","w","e","a","b","c"],
         "recipients":[{"id":"hq","kind":"headquarters","label":"总部"},{"id":"w","kind":"region","value":"W","parent":"hq"},
          {"id":"e","kind":"region","value":"E","parent":"hq"},{"id":"a","kind":"store","value":"X","parent":"w","label":"重名店"},
          {"id":"b","kind":"store","value":"Y","parent":"w"},{"id":"c","kind":"store","value":"X","parent":"e","label":"重名店"},
          {"id":"guarded","kind":"store","value":"Z","parent":"w"}],
         "roles":[{"id":"brief","kind":"headquarters","summary_only":True,"blocks":[{"id":"one","metric":"n","type":"summary"}]},
          {"id":"region","kind":"region","blocks":[{"id":"region","metric":"detail"}]},
          {"id":"store","kind":"store","blocks":[{"id":"store","metric":"detail"}]},
          {"id":"ledger","kind":"region","formats":["xlsx"],"blocks":[{"id":"sheet","metric":"detail"}]}]}}
    cfg={"data":d,"metrics":{"metrics":[{"id":"n","module":"aggregate","measures":[{"key":"count","op":"count"}]},
          {"id":"detail","module":"aggregate","dimensions":[{"key":"order","field":"order"}],"measures":[{"key":"amt","field":"amount","op":"sum","precision":0}]}]},"report":{"title":"真数据"}}
    r=[dict(region=region,shop=shop,order=n,amount=n) for n,(region,shop) in enumerate([("W","X"),("W","Y"),("E","X"),("W","Z")],1)]

    def publish(rows,expected):
        return dataset.publish_rows(profile,d,d["field_types"],lambda:(len(rows),iter(rows)),replace=True,expected=expected)
    publish(r,0)
    monkeypatch.setattr(delivered,"read_profile",lambda _path:deepcopy(cfg))
    api=FastAPI(); output=tmp_path/"batches"
    api.include_router(delivered.batch_router(profile.parent,output))
    return TestClient(api),cfg,publish,output,r


def review(client,**extra):
    return client.post("/api/batch-reports/shop/review",json={"roles":["brief","region","store","ledger"],"scope":["hq"],**extra})


def test_scope_is_pair_authorized_and_confirmation_is_one_time(tmp_path,monkeypatch):
    client,cfg,_,output,_=fixture(tmp_path,monkeypatch)
    assert not output.exists()
    view=review(client).json()
    assert (view["count"],view["recipientCount"],view["fileCount"],view["blockers"])==(8,6,8,0)
    assert not output.exists()
    assert view["entries"][0]["rows"]==3
    assert view["entries"][0]["blocks"][0]["rows"]==[["3"]]
    west=review(client,scope=["w","a","a"]).json()
    assert (west["count"],west["recipientCount"])==(4,3)
    mine=next(e for e in west["entries"] if e["objectId"]=="a")
    assert mine["rows"]==1 and mine["blocks"][0]["rows"]==[["1","1"]]
    assert "c" not in {e["objectId"] for e in west["entries"]}
    assert review(client,scope=["guarded"]).status_code==400
    empty=review(client,roles=["brief"],scope=["w"]).json()
    assert empty["count"]==0 and empty["blockers"] and "token" not in empty
    response=client.post("/api/batch-reports/shop/confirm",json={"token":west["token"]})
    assert response.is_success,response.text
    assert client.post("/api/batch-reports/shop/confirm",json={"token":west["token"]}).status_code==409
    f=next(f["name"] for f in response.json()["files"] if f["objectId"]=="a")
    url="/api/batch-reports/shop/"+west["token"]+"/files/"+f
    assert "<td>1</td>" in client.get(url).text and "<td>3</td>" not in client.get(url).text
    cfg["data"]["batch_delivery"]["allowed"].remove("a")
    assert client.get(url).status_code==409


def test_version_change_stale_and_missing_item_cannot_be_silent(tmp_path,monkeypatch):
    client,cfg,publish,output,rows=fixture(tmp_path,monkeypatch)
    good=review(client).json()
    publish(rows+rows[:1],1)
    resp=client.post("/api/batch-reports/shop/confirm",json={"token":good["token"]})
    assert resp.status_code==409 and not output.exists()
    cfg["data"]["batch_delivery"]["roles"][1]["blocks"][0]["metric"]="gone"
    bad=review(client,scope=["w"]).json()
    blocked=next(e for e in bad["entries"] if e["id"]=="region--w")
    assert len(bad["entries"])==4 and blocked["problems"]==["region：缺少必要指标定义"] and "token" not in bad
    assert not output.exists()


def test_roles_read_new_shared_definition_and_reject_previous_receipt(tmp_path,monkeypatch):
    client,cfg,_,out,_=fixture(tmp_path,monkeypatch)
    extra=deepcopy(cfg["data"]["batch_delivery"]["roles"][0]);extra["id"]="director"
    cfg["data"]["batch_delivery"]["roles"].append(extra)
    q={"roles":["brief","director"]}
    first=review(client,**q).json()
    assert [e["blocks"][0]["rows"] for e in first["entries"]]==[[["3"]],[["3"]]]
    cfg["metrics"]["metrics"][0]["measures"]=[{"key":"count","op":"sum","field":"amount","precision":0}]
    second=review(client,**q).json()
    assert [e["blocks"][0]["rows"] for e in second["entries"]]==[[["6"]],[["6"]]]
    assert client.post("/api/batch-reports/shop/confirm",json={"token":first["token"]}).status_code==409
    assert not out.exists()
