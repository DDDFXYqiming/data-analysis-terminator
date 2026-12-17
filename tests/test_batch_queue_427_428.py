from hashlib import sha256
from threading import Event
from time import monotonic, sleep

from terminator.api import batch_delivery as delivery
from terminator.api.batch_jobs import dump

from .test_batch_delivery_417_424 import fixture,review

URL="/api/batch-reports/shop"


def wait_for(api,path,predicate):
    deadline=monotonic()+12
    while monotonic()<deadline:
        res=api.get(path)
        assert res.is_success,res.text
        value=res.json()
        if predicate(value):
            return value
        sleep(.04)
    raise AssertionError(value)


def test_locked_retry_keeps_other_format_file_and_proves_original_data(tmp_path,monkeypatch):
    ready=Event()
    release=Event()
    allow=Event()
    original=delivery._render_html
    calls=[]
    def controlled(entry,period,version,path):
        calls.append(entry["id"])
        if entry["id"]=="store--a" and not allow.is_set():
            ready.set()
            if release.wait(8):
                path.write_text("unfinished",encoding="utf-8")
                raise OSError("test interruption")
        return original(entry,period,version,path)
    monkeypatch.setattr(delivery,"_render_html",controlled)
    api,cfg,publish,out,records=fixture(tmp_path,monkeypatch)
    roles=cfg["data"]["batch_delivery"]["roles"]
    next(x for x in roles if x["id"]=="store")["formats"]=["html","xlsx"]
    data=review(api,scope=["w"]).json()
    r=api.post(URL+"/confirm",json={"token":data["token"],"background":True})
    assert r.is_success,r.text
    token=r.json()["batch"]
    base=URL+"/"+token
    try:
        assert ready.wait(8)
        wait_for(api,base+"/progress",lambda x:x["counts"]["running"]==1)
        assert api.post(base+"/retry",json={"entry":"store--a","format":"html"}).status_code==409
    finally:
        release.set()
    end=wait_for(api,base+"/progress",lambda x:x["phase"]=="settled")
    assert (end["counts"]["done"],end["counts"]["partial"])==(3,1)
    partial=api.get(base+"/progress",params={"q":"重名店","status":"problems","limit":1}).json()
    assert partial["selected"]==1 and partial["entries"][0]["id"]=="store--a"
    history=api.get(URL+"/history/"+token).json()
    assert [f["format"] for f in history["files"] if f["entryId"]=="store--a"]==["xlsx"]
    folder=out/"shop"/token
    old={f["name"]:(sha256((folder/f["name"]).read_bytes()).hexdigest(),(folder/f["name"]).stat().st_mtime_ns)
         for f in history["files"]}
    assert not any(p.is_dir() for p in folder.glob(".render-*"))
    # Same immutable scope but different new data: a successful retry must not read it.
    publish([dict(r,amount=r["amount"]+800) for r in records],1)
    allow.set()
    assert api.post(base+"/retry",json={"entry":"store--a","format":"html"}).is_success
    fresh=wait_for(api,base+"/progress",lambda x:x["phase"]=="settled")
    assert fresh["counts"]["done"]==4 and calls.count("store--a")==2
    slot=next(r["formats"][0] for r in fresh["entries"] if r["id"]=="store--a")
    assert [a["status"] for a in slot["attemptLog"]]==["failed","done"]
    assert all(a["startedAt"] and a["finishedAt"] for a in slot["attemptLog"])
    assert all(calls.count(i)==1 for i in set(calls)-{"store--a"})
    res=api.get(URL+"/history/"+token).json()
    item=next(f for f in res["files"] if f["entryId"]=="store--a" and f["format"]=="html")
    html=api.get(base+"/files/"+item["name"])
    assert "<td>1</td>" in html.text and "<td>801</td>" not in html.text
    for fname,state in old.items():
        p=folder/fname
        assert (sha256(p.read_bytes()).hexdigest(),p.stat().st_mtime_ns)==state
    assert api.post(base+"/retry",json={}).status_code==409

    # Simulate a persisted running item after an abrupt exit; no lease is held.
    import json
    manifest_path=folder/"manifest.json"
    raw=json.loads(manifest_path.read_text())
    interrupted=next(row for row in raw["entries"] if row["id"]=="store--a")
    slot=next(slot for slot in interrupted["formats"] if slot["format"]=="html")
    raw["files"]=[f for f in raw["files"] if f["name"]!=item["name"]]
    slot["status"]="running"
    raw["phase"]="running"
    dump(manifest_path,raw)
    interrupted=api.get(base+"/progress",params={"status":"problems"}).json()
    assert interrupted["phase"]=="settled" and interrupted["selected"]==1
    cfg["data"]["batch_delivery"]["allowed"].remove("a")
    assert api.post(base+"/retry",json={"entry":"store--a"}).status_code==409
