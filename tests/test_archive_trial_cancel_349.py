import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api import report_reading
from terminator.api.report_reading import review_router


def test_active_trial_cancel_retry_and_atomic_outcome(tmp_path, monkeypatch):
    app = FastAPI()
    app.include_router(review_router(tmp_path))
    client = TestClient(app)
    root = "/api/report-reviews"
    source = "# 2026-06\n\n投诉率 50.00%".encode()
    key = client.post(root, files={"report": ("June.md", source)}).json()["id"]
    url = f"{root}/{key}"
    assert client.put(url+"/periods", json={"month":"2026-06","key":key}).status_code==200
    raw = b"order_id,order_date,status,complaint\n1,2026-06-01,ok,yes\n2,2026-06-01,ok,no\n"
    assert client.post(url+"/materials", files={"material":("June.csv",raw)}, data={"month":"2026-06"}).status_code==200
    old = client.get(url+"/trial").json()
    params = {"revision":old["revision"],"order":"order_id","status":"status","complaint":"complaint",
              "cancelled":"cancelled","flagged":"yes"}
    active = url+"/trial/run"
    working, release = Event(), Event()
    actual = report_reading.compute
    def slow(*args,**kwargs):
        working.set()
        assert release.wait(6)
        return actual(*args,**kwargs)
    monkeypatch.setattr(report_reading,"compute",slow)
    with ThreadPoolExecutor() as pool:
        f = pool.submit(client.post,active,json=params)
        try:
            assert working.wait(6)
            pending = client.get(active).json()
            assert pending["status"]=="running" and pending["stage"]=="读取明细"
            assert client.post(active,json=params).json()["id"]==pending["id"]
            assert client.post(url+"/trial",json=params).status_code==409
            assert client.post(active,json={**params,"flagged":"no"}).status_code==409
            cancelled = client.post(active+"/"+pending["id"]+"/cancel").json()
            assert cancelled["status"]=="cancelled" and cancelled["id"]==pending["id"]
        finally:
            release.set()
        assert f.result(timeout=6).status_code==202
    assert client.get(url+"/trial").json()==old
    assert client.get(active).json()["status"]=="cancelled"
    working.clear(); release.clear()
    with ThreadPoolExecutor() as pool:
        f = pool.submit(client.post,url+"/trial",json=params)
        try:
            assert working.wait(6)
            legacy = client.get(active).json()
            assert legacy["status"]=="running" and legacy["id"]!=pending["id"]
            # An identical new UI request only joins the actual legacy attempt.
            assert client.post(active,json=params).json()["id"]==legacy["id"]
            assert client.post(active,json={**params,"flagged":"no"}).status_code==409
            assert client.post(active+"/"+legacy["id"]+"/cancel").json()["status"]=="cancelled"
        finally:
            release.set()
        assert f.result(timeout=6).status_code==409
    assert client.get(url+"/trial").json()==old
    second = client.post(active,json=params).json()
    now = client.get(active).json()
    assert second["id"]==now["id"]!=pending["id"] and now["status"]=="complete"
    assert client.post(active+"/"+pending["id"]+"/cancel").status_code==409
    assert client.post(active+"/"+now["id"]+"/cancel").json()["status"]=="complete"
    result = client.get(url+"/trial").json()
    assert result["periods"][0]["orders"]["rate"]=="50.00"
    assert result["decision"]=="pending" and result["revision"]==old["revision"]+1
    sync = client.post(url+"/trial",json={**params,"revision":result["revision"]})
    assert sync.status_code==200 and sync.json()["periods"][0]["orders"]["rate"]=="50.00"
    assert client.get(active).json()["status"]=="complete"
    with sqlite3.connect(tmp_path/"reviews.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM review_trials").fetchone()[0]==1
        assert db.execute("SELECT original FROM reviews WHERE id=?",(key,)).fetchone()[0]==source
        assert db.execute("SELECT original FROM materials WHERE draft=?",(key,)).fetchone()[0]==raw
