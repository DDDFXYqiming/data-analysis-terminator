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


RANGE = {"detail_range_field": "temperature", "detail_min": 10, "detail_max": 20}
EXTRA_COLUMNS = [f"band_{i}" for i in range(22)]
WIDE_FIELDS = {"sid": "keyword", "period": "keyword", "reading": "integer",
               "temperature": "integer", **{name: "integer" for name in EXTRA_COLUMNS}, "secret_note": "keyword"}
WIDE_OUTPUT = ["sid", "reading", *EXTRA_COLUMNS]


def wide_sensor_rows(n, excluded):
    identical = {"sid": "duplicate-boundary", "period": "2026-02", "reading": 0, "temperature": 10,
                 **dict.fromkeys(EXTRA_COLUMNS, 0), "secret_note": SENTINEL}
    for i in range(n + excluded):
        if i in (0, n-1):
            yield dict(identical)
            continue
        temp = (10+i % 11) if i < n else (None, 9, 21, 10)[i % 4]
        period = "2026-01" if i >= n and i % 4 == 3 else "2026-02"
        yield {"sid": f"sensor-{i % 53}", "period": period, "temperature": temp,
               "reading": None if i == 1 or i % 17 == 0 else i % 7, "secret_note": SENTINEL,
               **{name: (i + j) % 3 for j, name in enumerate(EXTRA_COLUMNS)}}


def setup_wide(root, engine, *, authorized_limit=None):
    profile, data, _ = configuration(root, {k: v for k, v in engine.items() if k != "index_uuid"}, page_rows=7400)
    data.update(field_types=WIDE_FIELDS, required_fields=list(WIDE_FIELDS))
    def edit(part, modify):
        path = profile / f"{part}.yaml"
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        modify(payload)
        path.write_text(yaml.safe_dump(payload, allow_unicode=True), encoding="utf-8")
    edit("data", lambda d: d.update(data))

    def metrics(m):
        # The existing UI uses the normal create-metric endpoint; set up the
        # independent aggregate here, then create the detail through that API.
        m["metrics"] = [x for x in m["metrics"] if x["id"] != "original"]
        m["metrics"][0]["filters"] = [{"field": "temperature", "op": op, "value": v}
                                      for op, v in (("gte", 10), ("lte", 20))]
    edit("metrics", metrics)

    def report(out):
        out["outputs"] = {}
    edit("report", report)

    def sheets(out):
        out["ledgers"]["raw"]["sheets"][0]["columns"] = [{"key": c, "label": c} for c in WIDE_OUTPUT]
    edit("render", sheets)

    policy = profile.parent.parent / "data" / "table_access.json"
    policy.parent.mkdir(exist_ok=True)
    source_identity = ({"dataset": data["dataset_id"]} if "dataset_id" in data
                       else {"index": data["es_index"], "index_uuid": engine["index_uuid"]})
    grant = {**source_identity, "fields": {k: k for k in (*WIDE_OUTPUT, "temperature")},
             "month_field": "period", "target_month": "2026-02"}
    if authorized_limit is not None:
        grant["max_cells"] = authorized_limit
    policy.write_text(json.dumps({profile.name: {"original": grant}}), encoding="utf-8")
    return profile, data, policy, grant


def save_wide(client, profile):
    # Observe the Generic MetricCreator entry point, not a patched executor.
    saved = client.post(f"/api/profiles/{profile.name}/metrics", json={
        "id": "original", "module": "source_detail", "params": {"detail_fields": WIDE_OUTPUT, **RANGE},
    })
    assert saved.status_code == 201, saved.text
    from terminator.config.profile import read_profile

    stored = next(x for x in read_profile(str(profile))["metrics"]["metrics"] if x["id"] == "original")
    assert all(stored[k] == v for k, v in RANGE.items()) and stored["detail_fields"] == WIDE_OUTPUT


def wide_download(client, profile):
    started = client.post("/api/reports/run", json={"profile": profile.name})
    assert started.status_code == 200, started.text
    job = started.json()["jobId"]
    for _ in range(650):
        reply = client.get(f"/api/reports/jobs/{job}")
        assert reply.status_code == 200
        state = reply.json()
        if state["status"] not in ("queued", "running"):
            break
        time.sleep(.09)
    assert state["status"] == "done" and not state.get("mock"), state
    [name] = [x["name"] for x in state["outputs"] if x["name"].endswith(".xlsx")]
    result = client.get(f"/api/reports/jobs/{job}/files/{quote(name, safe='')}")
    assert result.status_code == 200, result.status_code
    from io import BytesIO

    evidence_dir = os.environ.get("DAT_TEST_852_EVIDENCE")
    if evidence_dir:
        (Path(evidence_dir) / f"{job}.xlsx").write_bytes(result.content)
    return job, load_workbook(BytesIO(result.content), read_only=True, data_only=True)


def verify_wide(workbook, input_rows, proposed, *, status="complete"):
    allowed = [r for r in input_rows if r["period"] == "2026-02" and r["temperature"] is not None
               and 10 <= r["temperature"] <= 20]
    reference = Counter(tuple(r[c] for c in WIDE_OUTPUT) for r in allowed)
    values = [r["reading"] for r in allowed if r["reading"] is not None]
    assert read(workbook, "独立聚合", "n") == [(len(allowed), len(values), pytest.approx(sum(values)/len(values), abs=1e-6))]
    [scope] = read(workbook, "原始范围", "status")
    assert scope[:3] == (status, None if status == "denied" else len(allowed),
                         len(allowed) if status == "complete" else 0)
    counts = Counter()
    duplicate_pages = 0
    pages = [key for key in workbook.sheetnames if key.startswith("逐行明细")]
    repeated = ("duplicate-boundary", *([0] * (len(WIDE_OUTPUT)-1)))
    for key in pages:
        cells = list(workbook[key].values)
        assert cells[0] == tuple(WIDE_OUTPUT)  # No temperature or other hidden field.
        page = Counter(cells[1:])
        counts.update(page)
        duplicate_pages += bool(page[repeated])
    if status == "complete":
        assert counts == reference and counts[repeated] == 2
        assert any(r[1] is None for r in counts) and any(r[1] == 0 for r in counts)
        if proposed:
            assert len(pages) >= 3 and duplicate_pages == 2 and "授权数值筛选" in scope[3]
    else:
        assert not counts
    return len(allowed), len(values), sum(values)/len(values), len(pages), scope[3]


def test_filtered_excel_budget_authorization_and_revocation(tmp_path, monkeypatch):
    from terminator.analysis.portable import runtime

    ds = dataset.new_id()
    profile, data, policy, original = setup_wide(tmp_path, {"engine":"duckdb", "dataset_id":ds})
    sample = list(wide_sensor_rows(16, 4))
    dataset.publish_rows(profile, data, WIDE_FIELDS, lambda: (len(sample), iter(sample)), replace=True)
    monkeypatch.setattr(APP,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(APP,"REPO_ROOT",tmp_path)
    # Small diagnostic only: production retains its real 500k default.
    monkeypatch.setattr(detail_delivery, "MAX_CELLS", 200)
    records = runtime.record_pages
    scans = []
    def track(*args):
        scans.append(args[2])
        yield from records(*args)
    monkeypatch.setattr(runtime, "record_pages", track)

    with TestClient(APP.create_app()) as client:
        save_wide(client, profile)
        before = client.get("/api/reports/preview", params={"profile": profile.name, "refresh": True})
        assert before.is_success and "preview_only" in before.text and "duplicate-boundary" not in before.text
        assert not scans
        _, w = wide_download(client, profile)
        with closing(w):
            *_, reason = verify_wide(w, sample, False, status="limited")
            assert "200 个单元格" in reason and "最多 8 行" in reason
        assert len(scans) == 1 and scans[0] == [*WIDE_OUTPUT, "temperature"]
        permitted = {**original, "max_cells": len(WIDE_OUTPUT)*16}
        policy.write_text(json.dumps({profile.name: {"original": permitted}}), encoding="utf-8")
        _, w = wide_download(client, profile)
        with closing(w):
            verify_wide(w, sample, False)
        assert len(scans) == 2
        filtered = {k: v for k,v in permitted["fields"].items() if k != "temperature"}
        policy.write_text(json.dumps({profile.name: {"original": {**permitted, "fields": filtered}}}), encoding="utf-8")
        _, w = wide_download(client, profile)
        with closing(w):
            verify_wide(w, sample, False, status="denied")
        assert len(scans) == 2              # Losing only the hidden filter grant prevents every raw read.
        policy.unlink()
        _, w = wide_download(client, profile)
        with closing(w):
            verify_wide(w, sample, False, status="denied")
        assert len(scans) == 2
    assert not list((storage(profile)/"source-detail-scratch").iterdir())
    assert not any("duplicate-boundary" in path.read_text(errors="ignore") for path in storage(profile).glob("*.json"))


@pytest.mark.parametrize("params", [
    {"detail_min": 10}, {"detail_range_field": "temperature"},
    {**RANGE, "detail_min": 30}, {**RANGE, "detail_max": True},
    {**RANGE, "detail_range_field": "secret_note"}, {**RANGE, "detail_max": 20.5},
])
def test_numeric_detail_range_rejects_malformed_config(params):
    with pytest.raises(ValueError):
        source_detail._range(params, {"field_types": WIDE_FIELDS})


@pytest.mark.parametrize("value", [True, 0, -1, 1_000_001, "600000"])
def test_grant_cell_budget_does_not_accept_invalid_or_uncapped_values(value):
    assert detail_delivery.cell_budget({"max_cells": value}) is None


def test_temp_space_limit_and_interrupt_cleanup(tmp_path, monkeypatch):
    from terminator.progress import PreviewCancelled
    from types import SimpleNamespace

    profile = (tmp_path/"profiles"/"budget")
    profile.mkdir(parents=True)
    scratch = storage(profile)/"source-detail-scratch"
    limit = detail_delivery.DISK_RESERVE
    disk = detail_delivery.shutil.disk_usage
    monkeypatch.setattr(detail_delivery.shutil, "disk_usage", lambda path: SimpleNamespace(free=limit))
    spool = detail_delivery.Spool(profile)
    try:
        spool.add([{"_source": {"reading": 0}}], ("reading",))
        assert spool.limited and not spool.read(("reading",)) and "临时盘" in spool.limit_reason
    finally:
        spool.close()
    assert not list(scratch.iterdir())
    monkeypatch.setattr(detail_delivery.shutil, "disk_usage", disk)
    spool = detail_delivery.Spool(profile)
    try:
        spool.add([{"_source": {"reading": 0}}], ("reading",))
        assert spool.read(("reading",)) == [{"reading": 0}]
        with monkeypatch.context() as pressure:
            pressure.setattr(detail_delivery.shutil, "disk_usage", lambda path: SimpleNamespace(free=limit))
            spool.add([{"_source": {"reading": 1}}], ("reading",))
        assert spool.limited and not spool.read(("reading",))
    finally:
        spool.close()
    assert not list(scratch.iterdir())
    metric = MetricDefinition("original", source_detail.NAME, params={"detail_fields": ["reading"]})
    context = {"data_profile": {}, "profile_path": profile,
               source_detail._GRANT: {"fields": {"reading": "Reading"}}}
    def pages():
        yield [{"_source": {"reading": 0}}]
        assert len(list(scratch.iterdir())) == 1
        raise PreviewCancelled("synthetic")
    with pytest.raises(PreviewCancelled, match="synthetic"):
        source_detail.Module().normalize_pages(metric, pages(), context)
    assert not list(scratch.iterdir())


def test_wide_es_filtered_budget_formal_excel(tmp_path, monkeypatch, caplog):
    from elasticsearch import Elasticsearch, helpers
    from terminator.config.settings import get_settings

    url = os.environ.get("DAT_TEST_852_WIDE_ES_URL")
    if not url:
        pytest.skip("opt-in isolated ES proof of more than 500,000 delivered cells")
    assert url == "http://127.0.0.1:27988"
    index = "dat-test-public-sensor-wide-852"
    source = list(wide_sensor_rows(22_000, 4_100))
    with Elasticsearch(url, max_retries=0, request_timeout=12) as es:
        assert es.info()["cluster_name"] == "dat-e-852-wide-isolated"
        assert not es.indices.exists(index=index)
        es.indices.create(index=index, settings={"number_of_replicas": 0},
                          mappings={"properties": {k: {"type": v} for k, v in WIDE_FIELDS.items()}})
        try:
            health = es.cluster.health(index=index, wait_for_status="green", timeout="8s")
            assert health["status"] == "green" and health["timed_out"] is False
            added, _ = helpers.bulk(es, ({"_index": index, "_id": str(i), "_source": row, "_op_type": "create"}
                                         for i, row in enumerate(source)), chunk_size=600, refresh=True)
            assert added == es.count(index=index)["count"] == len(source)
            identity = es.indices.get_settings(index=index, name="index.uuid")[index]["settings"]["index"]["uuid"]
            profile, _, _, _ = setup_wide(tmp_path, {"es_index": index, "index_uuid": identity}, authorized_limit=600_000)
            monkeypatch.setenv("ES_URL", url)
            get_settings.cache_clear()
            monkeypatch.setattr(APP, "PROFILES_DIR", profile.parent)
            monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
            # The authorized period without the new range would exceed even
            # the raised bound; the selected output still exceeds the default.
            n_before = sum(row["period"] == "2026-02" for row in source)
            assert n_before * len(WIDE_OUTPUT) > 600_000 > 22_000 * len(WIDE_OUTPUT) > 500_000
            with TestClient(APP.create_app()) as client:
                save_wide(client, profile)
                job, workbook = wide_download(client, profile)
                with closing(workbook):
                    match, valid, average, sheets, scope = verify_wide(workbook, source, True)
            assert match == 22_000 and sheets == 3
            assert "mixed ES scans and aggregations share one data snapshot" in caplog.text
            assert "pages=3 scanned=22000 processed=22000 matched=22000" in caplog.text
            assert es.indices.stats(index=index, metric="search")["indices"][index]["total"]["search"]["open_contexts"] == 0
            assert not list((storage(profile)/"source-detail-scratch").iterdir())
            print("formal wide Excel", job, "rows", match, "cells", match*len(WIDE_OUTPUT),
                  "unfiltered period rows", n_before, "valid", valid, "mean", round(average, 6), "sheets", sheets, scope)
        finally:
            es.indices.delete(index=index)
            get_settings.cache_clear()
