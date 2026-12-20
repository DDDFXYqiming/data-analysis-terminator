from __future__ import annotations

import csv
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import yaml
from elasticsearch import Elasticsearch, helpers

from terminator.analysis.metrics import execution, result_contract
from terminator.analysis.metrics.standalone import entity_geography as geo
from terminator.analysis.metrics.standalone.entity_scale import Module as Legacy
from terminator.api.schema_samples import from_schema
from terminator.config.profile import read_profile
from terminator.data import dataset
from terminator.data.query_scope import query_context
from tests.test_es_duration_quality_794 import DATA, FIXTURE, ROOT, defn

METRICS = yaml.safe_load((ROOT / "metrics.yaml").read_text(encoding="utf8"))["metrics"]
CONFIG = {m["id"]:m for m in METRICS}
TARGETS = ("geo_paths", "geo_grids", "geo_join")


def case(result, added=False):
    paths = result["geo_paths"]["geo_detail_rows"]
    january = {(row["region"], row["city"]): row for row in paths if row["month"]=="2026-01"}
    north, south = january["北","001"], january["南","001"]
    assert [north[key] for key in ("observed_rows","region_rows","month_rows","region_pct")] == [2,3,4,75]
    assert [south[key] for key in ("observed_rows","region_rows","month_rows","region_pct")] == [1,1,4,25]
    assert january["北","004"]["observed_rows"] == 1
    assert any(row["region"]=="北" and row["month"]=="2026-02" and row["city"] is None and row["county"] is None
               for row in paths)
    grid = {(row["month"],row["region"]):row for row in result["geo_grids"]["geo_grid_rows"]}
    order = ("observed_rows","active_grids","total_grids","grid_coverage_pct","state")
    assert [grid["2026-01","北"][key] for key in order] == [3,1,5,20,"ok"]
    assert [grid["2026-01","南"][key] for key in order] == [1,1,None,None,"missing_total"]
    assert [grid["2026-02","北"][key] for key in order] == [2,0,9,None,"missing_grid"]
    assert [grid["2026-02","南"][key] for key in order] == [1,1,0,None,"zero_total"]
    assert sum(row["observed_rows"] for row in grid.values()) == (10 if added else 8)
    pairs = {(row["month"],row["region"]): row for row in result["geo_join"]["rows"]}
    assert pairs.keys()==grid.keys()
    for key, info in grid.items():
        pair=pairs[key]
        assert pair["fact_rows"]==pair["grid_facts"]==info["observed_rows"]
        assert pair["active"]==info["active_grids"] and pair["pct"]==info["grid_coverage_pct"]
    assert ("2026-03","北") in pairs if added else not any(k[0]=="2026-03" for k in pairs)
    if added:
        assert [pairs["2026-03","北"][key] for key in ("active","authority","pct")] == [1,4,25]
        assert [pairs["2026-03","南"][key] for key in ("active","authority","pct")] == [1,None,None]
    assert "grid" not in paths[0] and "grid" not in next(iter(grid.values()))
    contract = result_contract.describe("entity_geography",CONFIG["geo_grids"])
    assert contract["composableRowSets"] == ["geo_grid_rows"]


def calculate(es, data, **context):
    return execution.execute_metrics(es,TARGETS,METRICS,{**query_context(None,None,data,""),"data_profile":data,**context})


def test_exact_duckdb_and_append(tmp_path):
    profile=tmp_path/"profiles"/"demo"
    profile.mkdir(parents=True)
    data={**DATA,"engine":"duckdb","dataset_id":dataset.new_id()}
    data.pop("es_index")
    for appended in (False,True):
        file=tmp_path/f"batch-{appended}.csv"
        with file.open("w",encoding="utf-8",newline="") as handle:
            writer=csv.DictWriter(handle,FIXTURE["FIELDS"])
            writer.writeheader(); writer.writerows(FIXTURE["rows"](append=appended))
        dataset.import_local(profile,data,file,replace=False,expected=int(appended))
        result=calculate(None,data,profile_path=str(profile))
        case(result,appended)
        assert result["geo_grids"]["source_engine"]=="duckdb"


def test_missing_conflict_excess_and_incomplete():
    params=CONFIG["geo_grids"]
    context={"data_profile":DATA}
    def row(month,region,grid,n,present,low,high):
        return dict(month=month,region=region,grid=grid,n=n,total_present=present,total_min=low,total_max=high)
    rows = [row("2026-01",None,"001",1,1,2,2),row("2026-02","A","001",1,1,1,1),
            row("2026-02","A","002",1,1,1,1),row("2026-03","A","001",2,2,1,2),
            row("2026-04","A","001",2,1,2,2)]
    response=dict(complete=True,approximate=False,engine="duckdb",total=7,groups=5,items=rows)
    module=geo.Module()
    values=module.normalize(defn(params),response,context)["geo_grid_rows"]
    assert [(v["state"],v["grid_coverage_pct"]) for v in values]==[
        ("missing_key",None),("exceeds_total",None),("conflict",None),("missing_total",None)]
    assert values[0]["active_grids"] is None
    assert module.normalize(defn(params),response,context)["units"]["active_grids"] == "个"
    assert geo._text(" 01") == " 01" and geo._text(" ") is None
    for changes in ({"complete":False},{"total":11},{"approximate":True},{"engine":"mock"}):
        with pytest.raises(ValueError,match="全量"):
            module.normalize(defn(params),{**response,**changes},context)
    assert result_contract.describe("entity_geography",CONFIG["geo_paths"]).get("composableRowSets", []) == []
    assert "geo_grids" not in from_schema(read_profile(str(ROOT)),[params])
    assert not hasattr(Legacy(),"build_analysis")


def test_real_es_exact_geo_optional(monkeypatch):
    url=os.environ.get("DAT_TEST_ES_GEO_URL")
    if not url:
        pytest.skip("requires the authorized isolated ES QA slot")
    assert urlsplit(url).hostname in ("127.0.0.1","localhost","::1")
    from terminator.analysis.portable import elasticsearch as portable_es

    monkeypatch.setattr(portable_es, "PAGE_SIZE", 2)
    name="dat-test-geo-"+uuid4().hex
    data={**DATA,"es_index":name}
    with Elasticsearch(url) as es:
        assert es.info()["cluster_name"]=="dat-794-geo-isolated"
        es.indices.create(index=name,settings={"number_of_replicas":0},mappings={"properties":FIXTURE["MAPPING"]})
        try:
            for added in (False,True):
                helpers.bulk(es,({"_index":name,"_id":r["rid"],"_source":r} for r in FIXTURE["rows"](append=added)),refresh=True)
                case(calculate(es,data),added)
        finally:
            es.indices.delete(index=name)
