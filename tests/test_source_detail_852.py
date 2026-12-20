from __future__ import annotations

import importlib
import json
import os
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import pytest
import yaml
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.analysis.metrics.execution import _request
from terminator.analysis.metrics.standalone import source_detail
from terminator.config.schema import MetricDefinition
from terminator.data import dataset, detail_delivery
from terminator.data.revisions import storage
from terminator.data.query_scope import query_context

FIELDS = {"sid": "keyword", "period": "keyword", "reading": "integer", "note": "text"}
SELECTED = ("sid", "reading")
SENTINEL = "synthetic-ungranted-note"
APP = importlib.import_module("terminator.api.app")


def fixtures(n):
    return [{"sid": "synthetic-" + str(i % 97), "period": "2026-02" if i % 171 else "2026-01",
             "reading": None if i % 19 == 0 else (i % 5), "note": SENTINEL}
            for i in range(n)] + [{"sid": "duplicate-one", "period": "2026-02", "reading": 64, "note": SENTINEL}] * 2


def configuration(root, db, *, sample=None, page_rows=4):
    profile = root / "profiles" / "sensor_detail"
    profile.mkdir(parents=True)
    detail = {"id": "original", "module": "source_detail", "detail_fields": list(SELECTED),
              **({"detail_sample_size": sample} if sample else {})}
    agg = {"id": "summary", "module":"aggregate", "measures":[{"key":"n","op":"count"},
            {"key":"valid","op":"present","field":"reading"}, {"key":"average","op":"avg","field":"reading","precision":6}]}
    data = {"adapter":"field_pool", "required_fields":list(FIELDS), "field_types":FIELDS,
            "month_field":"period","target_month":"2026-02", **db}
    def col(key):
        return {"key":key,"label":key}
    content = {"data":data, "metrics":{"metrics":[detail,agg]},
        "report":{"title":"传感器明细", "chapters":[{"id":"section","title":"巡检","sections":[
            {"id":"body","title":"统计与保密","renderer":"table_section", "metrics":["summary","original"]}]}],
            "outputs":{"markdown":[{"key":"markdown","filename":"sensor.md"}]}},
        "render":{"ledger_filename":"sensor.xlsx","ledger_directory":True,
            "content_templates":{"sections":{"body":{"blocks":[
                {"type":"table","metric":"summary","title":"汇总","rows":"items","columns":[col("n")]},
                {"type":"table","metric":"original","title":"正文不公开原行","rows":"detail_rows","strict_row_source":True,"columns":[col("sid")]}]}}},
            "ledgers":{"raw":{"metric":"original","sheets":[
                {"sheet_name":"逐行明细","rows":"detail_rows","limit_unbounded":True,"page_rows":page_rows,"columns":[col(k) for k in SELECTED]},
                {"sheet_name":"原始范围","rows":"detail_scope_rows","columns":[col(k) for k in ("status","matched","returned","reason")]}]},
                "totals":{"metric":"summary","sheets":[{"sheet_name":"独立聚合","rows":"items","columns":[col(k) for k in ("n","valid","average")]}]}}}
    }
    for part, value in content.items():
        (profile / f"{part}.yaml").write_text(yaml.safe_dump(value,allow_unicode=True),encoding="utf-8")
    return profile, data, detail


def permit(profile, engine):
    policy = profile.parent.parent / "data" / "table_access.json"
    policy.parent.mkdir(exist_ok=True)
    policy.write_text(json.dumps({profile.name:{"original":{
        **engine, "fields":{k:k for k in SELECTED},"month_field":"period","target_month":"2026-02"}}}),encoding="utf-8")
    return policy


def launch(client, profile):
    started=client.post("/api/reports/run",json={"profile":profile.name})
    assert started.status_code==200,started.text
    job = started.json()["jobId"]
    for _ in range(250):
        reply=client.get(f"/api/reports/jobs/{job}").json()
        if reply["status"] not in ("running","queued"):
            break
        time.sleep(.07)
    assert reply["status"]=="done" and not reply.get("mock"),reply
    def payload(ext):
        [target]=[x["name"] for x in reply["outputs"] if x["name"].endswith(ext)]
        result=client.get(f"/api/reports/jobs/{job}/files/{quote(target,safe='')}")
        assert result.status_code==200,result.text[:140]
        return result.content
    from io import BytesIO
    return load_workbook(BytesIO(payload(".xlsx")),read_only=True,data_only=True),payload(".md").decode()


def read(w, name, header):
    block=list(w[name].values)
    i=next(i for i,row in enumerate(block) if row[0]==header)
    return block[i+1:]


def compare(w, source, state=None, *, cross_window=False):
    actual=[]
    pages=[name for name in w.sheetnames if name.startswith("逐行明细")]
    for name in pages:
        actual.extend(read(w,name,"sid"))
    [status]=read(w,"原始范围","status")
    expected=Counter((r["sid"],r["reading"]) for r in source if r["period"]=="2026-02")
    n=sum(expected.values())
    [summary]=read(w,"独立聚合","n")
    valid=sum(cnt for (_,reading),cnt in expected.items() if reading is not None)
    assert summary[:2]==(n,valid)
    assert summary[2]==pytest.approx(sum(reading*cnt for (_,reading),cnt in expected.items() if reading is not None)/valid,abs=1e-6)
    if state=="limited":
        assert status[:3]==("limited",n,0) and actual==[]
    elif state=="denied":
        assert status[:3]==("denied",None,0) and actual==[]
    elif state=="sample":
        assert status[:3]==("sample",n,3) and len(actual)==3 and not (Counter(actual)-expected)
    else:
        assert len(pages)>=3 and (not cross_window or n > 10_000)
        assert status[:3]==("complete",n,n) and Counter(actual)==expected
        assert Counter(actual)[("duplicate-one",64)]==2
    print("workbook verification",status[:3],"distinct projected tuples",len(expected),
          "export page count",len(pages),"independent",summary[:3])
    assert SENTINEL not in repr([list(w[s].values) for s in w.sheetnames])


@pytest.mark.parametrize("mode",["complete","denied","sample","limited"])
def test_formal_actual_workbook_and_original_multiset(tmp_path,monkeypatch,mode):
    n=22 if mode=="complete" else 10
    dataset_id=dataset.new_id()
    profile,data,metric=configuration(tmp_path,{"engine":"duckdb","dataset_id":dataset_id},sample=3 if mode=="sample" else None)
    original=fixtures(n)
    dataset.publish_rows(profile,data,FIELDS,lambda:(len(original),iter(original)),replace=False,expected=0)
    if mode!="denied":
        permit(profile,{"dataset":dataset_id})
    if mode=="limited":
        monkeypatch.setattr(detail_delivery,"MAX_CELLS",4)
    monkeypatch.setattr(APP,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(APP,"REPO_ROOT",tmp_path)
    with TestClient(APP.create_app()) as client:
        before=client.get("/api/reports/preview",params={"profile":profile.name,"refresh":True})
        assert before.is_success and not before.json()["mock"], before.text
        assert "duplicate-one" not in before.text and SENTINEL not in before.text
        assert "preview_only" in before.text
        w,md=launch(client,profile)
        with closing(w):
            compare(w,original,mode)
        assert "duplicate-one" not in md and SENTINEL not in md
        assert "synthetic-0" not in md
    scratch=storage(profile)/"source-detail-scratch"
    assert not scratch.exists() or not list(scratch.iterdir())
    for path in storage(profile).glob("*.json"):
        assert "duplicate-one" not in path.read_text(errors="ignore")


def test_no_source_reads_for_default_preview_and_missing_grant(tmp_path):
    class NoReads:
        def __getattr__(self,name):
            raise AssertionError("attempted source read "+name)
    for data in ({"engine":"duckdb","dataset_id":"unknown"}, {"es_index":"isolated-index"}):
        profile=tmp_path/"profiles"/"demo"
        for formal in ((),{"original"}):
            defn=MetricDefinition("original",source_detail.NAME,params={"detail_fields":list(SELECTED)})
            req=_request(defn,{"es":NoReads(),"snapshot":NoReads(),"profile_path":str(profile),
                             "data_profile":data,source_detail.WORKBOOK:formal})
            assert req.body is None and not req.scroll
            status=req.module.normalize(defn,{},req.context)
            assert status["status"]==("denied" if formal else "preview_only") and not status["detail_rows"]


def test_revoked_grant_does_not_reuse_previous_generation(tmp_path, monkeypatch):
    dataset_id=dataset.new_id()
    profile,data,_=configuration(tmp_path,{"engine":"duckdb","dataset_id":dataset_id},sample=3)
    source=[r for r in fixtures(10) if r["period"]=="2026-02"]
    dataset.publish_rows(profile,data,FIELDS,lambda:(len(source),iter(source)),replace=False,expected=0)
    grant=permit(profile,{"dataset":dataset_id})
    monkeypatch.setattr(APP,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(APP,"REPO_ROOT",tmp_path)
    with TestClient(APP.create_app()) as client:
        w,_=launch(client,profile)
        with closing(w):
            compare(w,source,"sample")
        grant.unlink()
        w,_=launch(client,profile)
        with closing(w):
            compare(w,source,"denied")


def test_legacy_low_score_limit_is_not_an_original_rows_exit():
    from terminator.analysis.metrics.standalone.duration_quality_cube import QualitySpec, Cube, LOW_MODE, LOW_LIMIT

    rules=QualitySpec.parse({"duration_quality_axes":["@month"],"duration_quality_score_field":"reading",LOW_MODE:"full",LOW_LIMIT:2})
    cube=Cube(rules,False,24*3_600_000_000)
    for i in range(3):
        cube.add({"reading":2}.get, str, {"@month":"2026-02"}, None, "start_missing", None)
    sheet=cube.finish()
    assert sheet["quality_low_score_summary"][0]["low_total"]==3
    assert not sheet["quality_low_score_rows"]  # The existing cap stays intact.
    assert sheet["quality_low_score_summary"][0]["status"]=="over_limit"


def test_true_es_over_search_window_and_shared_aggregate(tmp_path,monkeypatch,caplog):
    from elasticsearch import Elasticsearch,helpers
    from terminator.config.settings import get_settings

    url=os.environ.get("DAT_TEST_852_ES_URL")
    if not url:
        pytest.skip("only the coordinator's isolated loopback ES slot")
    assert url=="http://127.0.0.1:27752"
    index="dat-852-sensor-public"
    source=fixtures(10400)
    with Elasticsearch(url,max_retries=0,request_timeout=10) as es:
        info=es.info()
        assert info["cluster_name"]=="dat-b-852-standalone" and info["version"]["number"]=="8.17.4"
        assert not es.indices.exists(index=index)
        try:
            assert es.indices.create(index=index,settings={"number_of_replicas":0},
                   mappings={"properties":{k:{"type":t} for k,t in FIELDS.items()}})["acknowledged"]
            state=es.cluster.health(index=index,wait_for_status="green",timeout="8s")
            assert state["status"]=="green" and state["timed_out"] is False
            created,_=helpers.bulk(es,({"_index":index,"_source":row,"_id":str(i),"_op_type":"create"}
                                          for i,row in enumerate(source)),refresh=True)
            assert created==len(source) and es.get(index=index,id="0")["_source"]==source[0]
            identity=es.indices.get_settings(index=index,name="index.uuid")[index]["settings"]["index"]["uuid"]
            profile,data,_=configuration(tmp_path,{"es_index":index},page_rows=3600)
            permit(profile,{"index":index,"index_uuid":identity})
            monkeypatch.setenv("ES_URL",url)
            get_settings.cache_clear()
            monkeypatch.setattr(APP,"PROFILES_DIR",profile.parent)
            monkeypatch.setattr(APP,"REPO_ROOT",tmp_path)
            with TestClient(APP.create_app()) as client:
                w,md=launch(client,profile)
                with closing(w):
                    compare(w,source,cross_window=True)
                assert SENTINEL not in md and "duplicate-one" not in md
            logs=(tmp_path/"logs"/"api.log").read_text() if (tmp_path/"logs"/"api.log").is_file() else ""
            assert "mixed ES scans and aggregations share one data snapshot" in caplog.text+logs
        finally:
            if es.indices.exists(index=index):
                es.indices.delete(index=index)
            get_settings.cache_clear()


def test_duck_true_over_fetch_batch(tmp_path,monkeypatch):
    if os.environ.get("DAT_TEST_852_LARGE_DUCK")!="yes":
        pytest.skip("opt-in integration acceptance; the normal suite uses small facts")
    dataset_id=dataset.new_id()
    profile,data,_=configuration(tmp_path,{"engine":"duckdb","dataset_id":dataset_id},page_rows=3600)
    original=fixtures(10400)
    dataset.publish_rows(profile,data,FIELDS,lambda:(len(original),iter(original)),replace=False,expected=0)
    permit(profile,{"dataset":dataset_id})
    monkeypatch.setattr(APP,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(APP,"REPO_ROOT",tmp_path)
    with TestClient(APP.create_app()) as client:
        w,md=launch(client,profile)
        with closing(w):
            compare(w,original,cross_window=True)
    assert SENTINEL not in md and "duplicate-one" not in md
