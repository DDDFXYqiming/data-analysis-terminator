from __future__ import annotations

import importlib
import os
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk
from fastapi.testclient import TestClient

from terminator.analysis.metrics.standalone.elapsed_duration_audit import Module, _time
from terminator.api.group_field import query_fields
from terminator.config.schema import MetricDefinition
from terminator.config.settings import get_settings
from terminator.data import dataset
from terminator.data.derived_fields import _date

FIELDS = dict(ticket="keyword", region="keyword", legacy_started="keyword", legacy_finished="keyword",
              legacy_state="keyword", legacy_month="keyword", dispatch_day="date", legacy_hours="number",
              configured_but_missing="keyword")
DURATION = {
    "duration_start_field":"legacy_started", "duration_end_field":"legacy_finished",
    "duration_status_field":"legacy_state", "duration_status_values":["accepted"],
    "duration_month_field":"legacy_month", "duration_region_field":"region",
}
TITLE = "旧索引时长口径"
KEY = "legacy_duration"

def fixture_documents():
    jan, feb = "2026-01", "2026-02"
    values = [
        (jan,"North","20260101000000","20260102000000.0","accepted"),
        (jan,"North","20260101000000.00","20260102000001.0","accepted"),
        (jan,"South",20260101090000,20260102100000.0,"accepted"),
        (jan,"North","2026-01-01T06:00:00","2026-01-01T06:00:00","accepted"),
        (jan,"North","20260101000000","20260102000000.01","accepted"),
        (jan,"North","20260101000000","2026-01-03","accepted"),
        (jan,"North","20260101000000","20260132000000.0","accepted"),
        (jan,"South","20260101000000",None,"accepted"),
        (jan,"South","20260101120000","20260101110000.0","accepted"),
        (jan,"South","20260101000000","20260103000000.0","ignored"),
        (jan,"North",None,"20260102000000","accepted"),
        (jan,"North","20260101000000.07","20260102000000","accepted"),
        (feb,"North","20260201000000","20260202000001","accepted"),
        (feb,"North","20260201000000","20260202000000","accepted"),
        (feb,"South","20260201000000","20260201110000","accepted"),
        (feb,"South","20260201000000","20260202000001",None),
    ]
    return [{"ticket":f"T{i:02}", "region":region, "legacy_started":start, "legacy_finished":end,
             "legacy_state":status, "legacy_month":month, "dispatch_day":month+"-01"}
            for i,(month,region,start,end,status) in enumerate(values)]


def write_profile(root: Path, index: str, *, readonly=False, engine="elasticsearch"):
    p = root / "legacy_time"
    p.mkdir(parents=True)
    config = {"es_index":index, "engine":engine, "adapter":"field_pool",
              "required_fields":["ticket","region"], "no_empty_fields":["ticket"],
              "field_types":FIELDS, "date_field":"dispatch_day",
              "field_aliases":{"流水":"ticket","区域":"region","旧起点":"legacy_started","旧终点":"legacy_finished",
                               "业务进度":"legacy_state","旧账期":"legacy_month"},
              "derived_fields":{"legacy_hours":{"op":"elapsed_hours","source":"legacy_started","end":"legacy_finished"}}}
    if readonly:
        config["connected_read_only"] = True
    if engine == "duckdb":
        config.pop("es_index")
        config.update(dataset_id=dataset.new_id())
    report = {"title":TITLE, "chapters":[{"id":"time", "title":"时间", "sections":[
        {"id":"old","title":TITLE,"renderer":"table_section","metrics":[KEY]},
    ]}], "outputs":{"html":[{"key":"html","filename":"legacy-duration.html"}],
                      "markdown":[{"key":"markdown","filename":"legacy-duration.md"}]}}
    kinds = [("month_rows","分月口径"), ("region_rows","分地区口径")]
    render = {"content_templates":{"sections":{"old":{"blocks":[
        {"type":"table","metric":KEY,"rows":rowset,"title":title,
         "columns":[{"key":"key","label":title}, {"key":"total","label":"取数"}, {"key":"valid","label":"有效量"},
                    {"key":"overdue","label":"超时量"}, {"key":"denominator","label":"分母"},
                    {"key":"overdue_pct","label":"超时率"}]} for rowset,title in kinds
    ]}}}}
    for name,val in (("data",config), ("metrics",{"metrics":[{"id":KEY,"module":"elapsed_duration_audit",**DURATION}]}),
                     ("report",report), ("render",render)):
        (p/f"{name}.yaml").write_text(yaml.safe_dump(val,allow_unicode=True),encoding="utf-8")
    return p, config


def populate_es(es, index):
    mapped = {k: {"type": "double" if t=="number" else t} for k,t in FIELDS.items() if k != "configured_but_missing"}
    mapped["not_declared"] = {"type":"keyword"}
    es.indices.create(index=index, settings={"number_of_replicas":0}, mappings={"properties":mapped})
    bulk(es, [{"_index":index, "_id":r["ticket"], "_source":r} for r in fixture_documents()], refresh=True)


def verify_totals(result):
    assert result["duration_totals"] == {
        "total":16, "valid":7, "overdue":3, "within_limit":4, "excluded":9, "denominator":7, "overdue_pct":42.86,
    }
    assert [(r["key"], r["total"], r["valid"],r["overdue"],r["denominator"]) for r in result["month_rows"]] == [
        ("2026-01",12,4,2,4), ("2026-02",4,3,1,3),
    ]
    assert [(r["key"], r["valid"],r["overdue"]) for r in result["region_rows"]] == [("North",5,2),("South",2,1)]
    assert {r["reason_code"]: r["count"] for r in result["exclusion_rows"]} == {
        "status_ineligible":1, "status_missing":1, "start_missing":1, "start_invalid":1,
        "end_missing":1, "end_invalid":3, "reversed":1,
    }


@pytest.mark.parametrize("clock", ["20260101000000.0","20260101000000.00",20260101000000,20260101000000.0,Decimal("20260101000000.000")])
def test_compact_clock_matches_derivation_without_losing_offset(clock):
    assert _time(clock,"UTC") == _date(clock) == datetime(2026,1,1)
    assert _time(clock,"+08:00") == datetime(2025,12,31,16)


@pytest.mark.parametrize("bad", ["20260132000000.0", "20260101000000.0000001", Decimal("20260101000000.0001"),
                                 "20260101.0", "2026-01-01", None, True, float("inf"), float("nan")])
def test_duration_never_guesses_bad_or_date_only_input(bad):
    assert _time(bad,"UTC") is None


@pytest.mark.parametrize("engine", ["duckdb","elasticsearch"])
def test_legacy_field_candidates_and_duration_real_engines(engine,tmp_path,monkeypatch):
    app=importlib.import_module("terminator.api.app")
    root=tmp_path/"profiles"
    index="dat-test-legacy-time-"+uuid4().hex
    p,data=write_profile(root,index,readonly=engine=="elasticsearch",engine=engine)
    monkeypatch.setattr(app,"PROFILES_DIR",root)
    monkeypatch.setattr(app,"REPO_ROOT",tmp_path)
    from contextlib import ExitStack
    with ExitStack() as stack:
        if engine=="elasticsearch":
            url=os.environ.get("DAT_TEST_ES_URL")
            if not url:
                pytest.skip("set DAT_TEST_ES_URL for the real legacy-index check")
            monkeypatch.setenv("ES_URL",url)
            monkeypatch.setenv("ES_PROFILE_BIND_INDEX",index)
            get_settings.cache_clear()
            stack.callback(get_settings.cache_clear)
            es=stack.enter_context(Elasticsearch(url))
            populate_es(es,index)
            stack.callback(es.indices.delete,index=index)
        else:
            schema={k:t for k,t in FIELDS.items() if k!="configured_but_missing"}
            docs=fixture_documents()
            for row in docs:
                for k in ("legacy_started","legacy_finished"):
                    if row[k] is not None:
                        row[k]=str(row[k])
            dataset.publish_rows(p,data,schema,lambda:(len(docs),iter(docs)),replace=False,expected=0)
        client=stack.enter_context(TestClient(app.create_app()))
        base=f"/api/profiles/{p.name}"
        config_file=p/"data.yaml"
        original=config_file.read_bytes()
        response=client.get(base+"/editor-context")
        assert response.is_success,response.text
        body=response.json()
        fields={f["name"]:f for f in body["queryFields"]}
        assert fields["legacy_started"] == {"name":"legacy_started","type":"keyword","alias":"旧起点"}
        assert {"legacy_finished","legacy_month","legacy_state","legacy_hours"} <= fields.keys()
        assert "configured_but_missing" not in fields and "not_declared" not in fields
        assert body["parts"]["data"]["required_fields"]==["ticket","region"]
        detail=client.get(base).json()
        assert detail["queryFields"]==body["queryFields"]
        params={"profile":p.name,"refresh":True}
        report=client.get("/api/reports/preview",params=params)
        assert report.is_success and not report.json()["mock"],report.text
        result=report.json()["chapters"][0]["sections"][0]["blocks"][0]["data"]
        verify_totals(result)
        for module, mapping in (
            ("elapsed_duration_audit",DURATION),
            ("duplicate_groups",{"content_field":"legacy_started","grid_field":"region","time_field":"legacy_finished"}),
            ("history_compare",{"content_field":"legacy_finished","province_field":"region"}),
            ("terms_distribution",{"field":"legacy_month"}),
        ):
            reply=client.post(base+"/metrics",json={"id":"new_"+module,"module":module,"params":mapping})
            # The historical matching module itself is intentionally ES-only here.
            if engine=="duckdb" and module=="history_compare":
                assert reply.status_code==400,reply.text
            else:
                assert reply.status_code==201,reply.text
        assert config_file.read_bytes()==original



def test_direct_readonly_duration_trial_does_not_widen_declared_fields():
    definition = MetricDefinition(id="expiry", module="elapsed_duration_audit",
                                  params={**DURATION, "duration_end_field":"not_declared"})
    with pytest.raises(ValueError, match="当前授权"):
        Module().build_query(definition, {"data_profile":{"connected_read_only":True,"field_types":FIELDS}})


def test_unverified_optional_fields_are_not_candidates(monkeypatch,tmp_path):
    group=importlib.import_module("terminator.api.group_field")
    monkeypatch.setattr(group,"_source_properties",lambda d:None)
    _, data=write_profile(tmp_path,"literal-index")
    assert {x["name"] for x in query_fields(data)}=={"ticket","region"}
    data["connected_read_only"]=True
    monkeypatch.setenv("ES_PROFILE_BIND_INDEX","different-grant")
    get_settings.cache_clear()
    try:
        assert query_fields(data)==[]
    finally:
        get_settings.cache_clear()
