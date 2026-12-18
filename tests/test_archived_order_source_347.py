"""The exact generation's raw order, never a same-size replacement or a live lookup."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from terminator import report_archive_orders as versions
from terminator.api.profiles_io import write_profile
from terminator.api.report_evidence_routes import evidence_routes, evidence_input
from terminator.data import dataset
from terminator.report_evidence import store_id
from tests.test_order_evidence_347 import fixture


def test_receipt_reads_its_own_snapshot_and_rechecks_each_version_grant(tmp_path,caplog):
    target, parts, first = fixture(tmp_path, [
        ("archived-only-A", "ok", "yes", "North"), ("south-order", "ok", "no", "South"),
    ])
    key="f"*32
    parts["data"]["history_origin"]=key
    write_profile(target,{**parts,'report':{'chapters':[]},'render':{}})

    def connect():
        db=sqlite3.connect(tmp_path/"review-test.sqlite")
        db.row_factory=sqlite3.Row
        return db

    a,b,legacy="a"*32,"b"*32,"c"*32
    snapshots={}
    def archive(job,basis,snap,*,original=True):
        initial=(target,"2026-06",basis,parts,snap,None,True,{})
        summary=evidence_input(initial,{"2026-05":{"input_rows":2,"cancelled_rows":0,
                   "duplicate_valid_rows":0,"orders":{"numerator":1,"denominator":2}}})
        snapshots[job]=summary
        with connect() as db:
            versions.save(db,job=job,draft=key,basis=basis,profile=target.name,month="2026-06",
                          files="[]",evidence=summary.model_dump_json(),
                          source=versions.capture(target,parts,snap,None).model_dump_json() if original else None,binding="trusted-test")

    with connect() as db:
        db.execute("CREATE TABLE review_handoffs(draft TEXT PRIMARY KEY,profile TEXT)")
        db.execute("INSERT INTO review_handoffs VALUES (?,?)",(key,target.name))
    archive(a,"a"*64,first)
    archive(legacy,"c"*64,first,original=False)
    source=parts["data"]
    columns=source["field_types"]
    rows=[dict(zip(columns,values)) for values in [
        ("archived-only-B","ok","yes","2026-06-20","North"), ("south-order","ok","no","2026-06-20","South"),
    ]]
    dataset.publish_rows(target,source,columns,lambda:(2,iter(rows)),replace=True)
    second=dataset.current(target,source)
    archive(b,"b"*64,second)
    assert snapshots[a].points[0].rate==snapshots[b].points[0].rate=="50.00"

    app=FastAPI()
    def no_live(*_):
        raise AssertionError("historical receipt used a live profile snapshot")
    def bound(db, key):
        if not db.execute("SELECT 1 FROM review_handoffs WHERE draft=?",(key,)).fetchone():
            raise HTTPException(404,"no archived delivery")
        return versions.ArchiveBinding(target,"2026-06",parts,"trusted-test")
    app.include_router(evidence_routes(connect,no_live,no_live,archive_binding=bound))
    c=TestClient(app)
    endpoint=f"/{key}/order-evidence"
    def args(job, month="2026-06", store=""):
        return {"basis":job[0]*64,"job":job,"month":month,"store":store}
    def details(job,**kw):
        return c.post(endpoint+"/details",json=args(job,**kw))

    policy=tmp_path/"data"/"table_access.json"
    def grant(*available):
        policy.write_text(json.dumps({target.name:{"archive_order_evidence":{"grants":[
            {"dataset":first.dataset,"version":version,"month":"2026-06",
             "scope":["area",store_id("North")],"row_filters":source["row_filters"],
             "expires_at":(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()}
            for version in available]}}}))
    assert details(a).status_code==403
    grant(first.version,second.version)
    assert details(a).status_code==200, details(a).text
    assert details(a).json()["rows"][0]["order"]=="archived-only-A"
    assert details(b).json()["rows"][0]["order"]=="archived-only-B"
    assert details(a,store=store_id("North")).json()["rows"][0]["order"]=="archived-only-A"
    assert details(a,store=store_id("South")).status_code==403
    assert details(a,month="2026-05").status_code==410
    assert c.post(endpoint+"/details",json={**args(a),"basis":"b"*64}).status_code==404
    assert c.post("/"+"0"*32+"/order-evidence/details",json=args(a)).status_code==404
    assert c.get(endpoint,params=args(legacy)).json()["point"]["valid"]==2
    assert details(legacy).status_code==410
    grant(second.version)
    assert details(a).status_code==403 and details(b).status_code==200

    grant(first.version,second.version)
    manifest=first.path.parent/"versions.sqlite"
    original=manifest.with_name("paused.sqlite")
    manifest.rename(original)
    try:
        manifest.write_bytes(b"temporary broken sqlite")
        view=c.get(endpoint,params=args(a)).json()
        assert (view["point"]["valid"],view["details"])==(2,"temporarily_unavailable")
        assert details(a).status_code==503
    finally:
        original.replace(manifest)
    first.path.unlink()
    view=c.get(endpoint,params=args(a)).json()
    assert (view["point"]["valid"],view["details"])==(2,"historical_unavailable")
    assert details(a).status_code==410 and details(b).status_code==200
    assert "archived-only" not in caplog.text
    with connect() as db:
        db.execute("DELETE FROM review_handoffs WHERE draft=?",(key,))
    assert c.get(endpoint,params=args(b)).status_code==404
    assert details(b).status_code==404


def test_exact_version_file_does_not_fall_back_or_accept_changed_bytes(tmp_path):
    target, parts, snap = fixture(tmp_path,[("a","ok","yes","North")])
    assert dataset.at_version(target,parts["data"],snap.version)==snap
    reference=versions.capture(target,parts,snap,None)
    assert versions.matching_snapshot(target,reference)==snap  # prime cache
    before=snap.path.stat()
    original=snap.path.read_bytes()
    with snap.path.open("r+b") as stream:
        stream.seek(-1,os.SEEK_END)
        stream.write(bytes([original[-1]^1]))
    os.utime(snap.path,ns=(before.st_atime_ns,before.st_mtime_ns))
    assert snap.path.stat().st_size==before.st_size and snap.path.stat().st_mtime_ns==before.st_mtime_ns
    from pytest import raises
    with raises(dataset.DatasetVersionUnavailable):
        versions.matching_snapshot(target,reference)
    snap.path.write_bytes(original)
    assert versions.matching_snapshot(target,reference)==snap
