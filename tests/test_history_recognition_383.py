from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api import report_recognition
from terminator.api.report_reading import review_router


def test_recognition_failures_and_revocation_do_not_edit_local_draft(tmp_path: Path, monkeypatch):
    called = []

    async def fake(source, headers, modules):
        called.append((source,headers,modules))
        raise RuntimeError("fixture transport failed")

    monkeypatch.setattr(report_recognition,"request_candidates",fake)
    app=FastAPI()
    app.include_router(review_router(tmp_path))
    with TestClient(app) as c:
        r=c.post("/api/report-reviews",files={"report":("sample.md", "# 2026-06 归档\n\n只允许这段。\n\n不允许这段。")})
        assert r.is_success,r.text
        draft=r.json()
        base="/api/report-reviews/"+draft["id"]
        endpoint=base+"/recognition"
        assert c.get(endpoint).json()["status"]=="local" and not called
        assert c.post(endpoint,json={"sources":[1],"revision":0,"consent":False}).status_code==422
        assert c.post(endpoint,json={"sources":[95],"revision":0,"consent":True}).status_code==422
        assert not called
        assert c.post(endpoint,json={"sources":[1],"revision":0,"consent":True}).status_code==202
        for _ in range(30):
            current=c.get(endpoint).json()
            if current["status"]!="running":
                break
        assert current["status"]=="unavailable"
        assert called[0]==([{"index":1,"text":"只允许这段。"}],None,["object_conversion","metric_formula"])
        assert c.delete(endpoint).json()["status"]=="revoked"
        assert c.get(endpoint).json()["candidates"]==[]
        assert c.get(base).json()==draft
