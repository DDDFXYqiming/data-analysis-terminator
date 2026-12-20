from pathlib import Path

import pytest

from terminator.analysis.metrics.execution import execute_metrics, inspect_metric_work
from terminator.analysis.metrics.result_contract import validate_links
from terminator.analysis.metrics.standalone.category_concentration import exact_result, check_exact_binding
from terminator.analysis.metrics.standalone.group_ranking import rank_saved_rows
from terminator.data import dataset


def aggregate(metric, keys, measures=None):
    return {"id": metric, "module":"aggregate",
            "dimensions": [{"key":k,"field":k} for k in keys],
            "measures": measures or [{"key":"amount","op":"count"}]}


TREND = {"id":"adjacent", "module":"within_group_rank", "inputs":{"source":"monthly"},
         "rank_result_rows":"items", "rank_result_groups":["period","parent"], "rank_result_object":"child",
         "rank_result_value":"amount","rank_result_period_key":"period","rank_result_adjacent":True,
         "rank_limit":1,"rank_result_growth_threshold":30}
CONCENTRATION = {"id":"concentration","module":"category_concentration","inputs":{"source":"categories"},
                 "concentration_category_key":"parent","concentration_region_key":"region",
                 "concentration_count_key":"amount","cr_size":3}


def test_both_use_the_actual_declared_aggregate_without_new_query(tmp_path: Path):
    # For A, east is the volume leader (4/5), west the LQ leader:
    # East has 4 A + 6 B and west has only 1 A.
    tuples = [("2026-01","A","同名","东")]*4 + [("2026-02","A","同名","西")]
    tuples += [("2026-01","B","同名","东")]*4 + [("2026-02","B","同名","东")]*2
    path = tmp_path/"p"; path.mkdir()
    key_types = dict.fromkeys(("rid","period","parent","child","region"), "keyword")
    source = {"engine":"duckdb","adapter":"field_pool","dataset_id":dataset.new_id(),
              "identity_fields":["rid"],"field_types":key_types,"required_fields":list(key_types)}
    csv=tmp_path/"fact.csv"
    csv.write_text("rid,period,parent,child,region\n"+"".join(f"{i},{','.join(row)}\n" for i,row in enumerate(tuples)),encoding="utf-8")
    dataset.import_local(path,source,csv,replace=False,expected=0)
    definitions=[aggregate("monthly",("period","parent","child")),aggregate("categories",("parent","region")),TREND,CONCENTRATION]
    cfg={m["id"]:m for m in definitions}
    validate_links(definitions,cfg)
    with pytest.raises(ValueError,match="聚合计数"):
        check_exact_binding({**CONCENTRATION,"concentration_count_key":"other"},cfg)
    ctx={"data_profile":source,"profile_path":str(path)}
    jobs=inspect_metric_work(None,("adjacent","concentration"),definitions,ctx)
    assert {item["metric"]:item["work"] for item in jobs}=={
        "monthly":"query","categories":"query","adjacent":"derive","concentration":"derive"}
    out=execute_metrics(None,("adjacent","concentration"),definitions,ctx)
    feb= [r for r in out["adjacent"]["rows"] if r["period"]=="2026-02"]
    assert [(r["group1"],r["key"],r["delta"],r["change_pct"]) for r in feb]==[("A","同名",-3,-75),("B","同名",-2,-50)]
    concentration=out["concentration"]
    assert concentration["total"]==11
    a = next(r for r in concentration["rows"] if r["level1"]=="A")
    assert a["top_province"]=="东" and a["top_province_count"]==4 and a["lq_province"]=="西"
    assert a["top_province_lq"]==pytest.approx(.88) and a["lq_value"]==pytest.approx(2.2)
    assert a["cr3_share_pct"]==100 and a["hhi"]==pytest.approx(.68)
    west=next(r for r in concentration["detail_rows"] if r["level1"]=="A" and r["province"]=="西")
    assert west["share_in_province_pct"]==100 and west["share_in_level1_pct"]==20


def test_sequence_keeps_zero_missing_key_and_missing_calendar_month_separate():
    observations=[
        {"period":p,"parent":group,"child":"同名","amount":qty} for p,group,qty in (
        ("2025-12","A",10),("2026-01","A",13),("2026-02","A",0),("2026-03","A",1),("2026-04","A",2),
        ("2026-06","A",3),("2026-06","B",None),("2026-07","A",0),("2026-07","C",7))]
    result=rank_saved_rows(TREND,{"items":observations,"complete":True})
    a={r["period"]:r for r in result["rows"] if r["group1"]=="A"}
    assert a["2026-01"]["previous_period"]=="2025-12" and a["2026-01"]["change_pct"]==30
    assert a["2026-02"]["current_value"]==0 and a["2026-02"]["change_pct"]==-100
    assert a["2026-03"]["state"]=="上期为零" and a["2026-03"]["delta"]==1 and a["2026-03"]["change_pct"] is None
    assert a["2026-06"]["previous_value"] is None and a["2026-06"]["state"]=="缺上期"
    a_months=next(r for r in result["growth_month_rows"] if r["group1"]=="A")
    assert a_months["growth_months"]=="2026-04"
    assert {r["state"] for r in result["rows"] if r["period"]=="2026-07"}=={"可比","仅上期","仅本期"}
    assert rank_saved_rows(TREND,{"items":observations,"complete":True,"rowset_coverage":{"items":"limited"}})["rows"]==[]
    assert rank_saved_rows(TREND,{"items":[*observations,observations[0]],"complete":True})["rows"]==[]


@pytest.mark.parametrize("patch",[
    {"items":[{"parent":"A","region":None,"amount":3}]},
    {"items":[{"parent":"A","region":"X","amount":3}]*2},
    {"group_count":10000},
    {"approximate":True},
    {"rowset_coverage":{"items":"limited"}},
    {"items":[{"parent":"A","region":"X","amount":None}]},
])
def test_concentration_never_reports_partial_as_exact(patch):
    data={"items":[{"parent":"A","region":"X","amount":3}],"complete":True,"approximate":False,**patch}
    result=exact_result(CONCENTRATION,data,CONCENTRATION["inputs"])
    assert result["rows"]==result["detail_rows"]==[] and result["complete"] is False


def test_concentration_api_saves_then_reopens_binding_without_touching_legacy(tmp_path, monkeypatch):
    import importlib
    import json
    from fastapi.testclient import TestClient

    api=importlib.import_module("terminator.api.app")
    monkeypatch.setattr(api,"PROFILES_DIR",tmp_path)
    path=tmp_path/"synthetic_bundle";path.mkdir()
    entries={
        "data":{"es_index":"synthetic-concentration", "adapter":"field_pool","required_fields":["region","parent"],
                "field_types":{"parent":"keyword","region":"keyword"}},
        "metrics":{"metrics":[aggregate("categories",("parent","region"))]}, "report":{},
    }
    for part,v in entries.items():
        (path/f"{part}.json").write_text(json.dumps(v))
    classic={"id":"legacy_concentration","module":"category_concentration","params":{"province_field":"region","level1_field":"parent"}}
    exact={k:CONCENTRATION[k] for k in ("id","module","inputs")}
    exact["params"]={k:v for k,v in CONCENTRATION.items() if k not in exact}
    with TestClient(api.app) as client:
        base="/api/profiles/synthetic_bundle"
        created=client.post(base+"/metrics",json=classic)
        assert created.status_code == 201, created.text
        denied=client.post(base+"/metrics",json={**exact,"params":{**exact["params"],"concentration_count_key":"fictitious"}})
        assert denied.status_code == 400 and "聚合计数" in denied.json()["detail"]
        created=client.post(base+"/metrics",json=exact)
        assert created.status_code == 201, created.text
    before={m["id"]:m for m in json.loads((path/"metrics.json").read_text())["metrics"]}
    assert before["legacy_concentration"]=={k:v for k,v in classic.items() if k!="params"}|classic["params"]
    assert before["concentration"]=={k:v for k,v in exact.items() if k!="params"}|exact["params"]
    from terminator.api.schema_sample_adapters import extension_result
    from terminator.config.schema import MetricDefinition
    assert extension_result(MetricDefinition("concentration","category_concentration",inputs={"source":"categories"}),
                            {},{},[],{},None,None,{}) is None


def test_same_record_duplicate_signals_do_not_infer_members_from_totals():
    import json
    from terminator.analysis.metrics.result_contract import describe
    from terminator.analysis.metrics.standalone.duplicate_groups import Module
    from terminator.config.schema import MetricDefinition

    facts=[
        {"area":"A","grid":"g","label":"公开类","object":"物件","time":"2026-01-02T01:00:00","period":"2026-01",
         "body":"private-line-marker","rid":"ticket-deep-1"},
        {"area":"A","grid":"g","label":"内部分类","object":"物件","time":"2026-01-02T01:00:00","period":"2026-01",
         "body":"private-line-marker","rid":"ticket-deep-1"},
        {"area":"A","grid":"g","label":"公开类","object":"物件","time":"2026-02-02T01:00:00","period":"2026-02",
         "body":"private-line-marker","rid":"ticket-deep-2"},
        {"area":"A","grid":"different","label":"公开类","object":"物件","time":"2026-01-02T01:00:00","period":"2026-01",
         "body":"private-line-marker","rid":"ticket-deep-3"},
        {"area":"内部地点","grid":"g","label":"公开类","object":"物件","time":"2026-01-02T01:00:00","period":"2026-01",
         "body":"短","rid":"ticket-deep-4"},
        {"area":"内部地点","grid":"g","label":"公开类","object":"物件","time":"2026-01-02T01:00:00","period":"",
         "body":"短","rid":""},
    ]
    args={"duplicate_key":"province_grid_raw","duplicate_theme_attribution":True,"duplicate_month_field":"period",
          "province_field":"area","grid_field":"grid","object_field":"object","theme_field":"label","record_field":"rid",
          "content_field":"body","time_field":"time"}
    opts={**args,"duplicate_joint_review":True,"duplicate_joint_fragment":"marker","duplicate_joint_short_max":2,
          "duplicate_joint_public_regions":["A"],"duplicate_joint_public_themes":["公开类"]}
    data={"data_profile":{"field_types":dict.fromkeys(facts[0],"keyword")}}
    documents=[{"_source":r} for r in facts]
    result=Module().normalize_pages(MetricDefinition("joint","duplicate_groups",params=opts),[documents[:2],documents[2:]],data)
    a, private=result["exact_joint_province_rows"]
    assert (a["province"],a["observed"],a["eligible"],a["cross_month_rows"],a["monthly_leave_one"],a["multiple_order_groups"])==("A",4,4,3,1,1)
    assert private["province"]=="未公开组 001" and private["cross_month_rows"] is None and private["monthly_leave_one"] is None
    assert private["multiple_order_groups"] is None
    grouped={(r["province"],r["theme"]):(r["involved"],r["fragment_hits"],r["short_hits"]) for r in result["exact_joint_theme_rows"]}
    assert grouped[("A","公开类")]==(2,2,0) and grouped[("A","未公开组 001")]==(1,1,0)
    assert grouped[("未公开组 001","公开类")]==(2,0,2)
    wire=json.dumps(result,ensure_ascii=False)
    assert not any(v in wire for v in ("private-line","marker","ticket-deep","内部分类","内部地点","distinct_orders","_source"))
    assert set(describe("duplicate_groups",opts)["rowSets"])=={"exact_joint_province_rows","exact_joint_theme_rows"}
    legacy=Module().normalize_pages(MetricDefinition("old","duplicate_groups",params=args),[documents],data)
    assert "exact_attribution_groups" in legacy and "exact_joint_province_rows" not in legacy


def test_same_record_duration_never_counts_missing_status_as_unmatched():
    import json
    from terminator.analysis.metrics.result_contract import describe
    from terminator.analysis.metrics.standalone.elapsed_duration_audit import Module
    from terminator.config.schema import MetricDefinition

    common={"duration_start_field":"start","duration_end_field":"end","duration_region_field":"r",
            "duration_month_field":"period","duration_timezone":"+08:00"}
    opts={**common,"duration_joint_review":True,"duration_joint_time_condition":"minute_equals_period_month",
          "duration_joint_content_field":"body","duration_joint_fragment":"词","duration_joint_short_max":3,
          "duration_joint_unmatched_field":"tag","duration_joint_unmatched_values":["否"],
          "duration_joint_matched_values":["是"],"duration_joint_public_regions":["允许地区"]}
    facts=[
        {"r":"允许地区","period":"2026-01","start":"20260108000100.0","end":"20260108000700","body":"词","tag":"否"},
        {"r":"允许地区","period":"2026-01","start":"20260108000400","end":"20260108000100","body":"长些的词","tag":"未知"},
        {"r":"允许地区","period":"2026-01","start":"坏","end":"2026-01-08","body":"无关","tag":"否"},
        {"r":"私下地区","period":"2026-02","start":"20260208000100","end":"","body":"词","tag":"未检查"},
        {"r":"私下地区","period":"2026-02","start":"","end":"","body":"","tag":None},
    ]
    context={"data_profile":{"field_types":dict.fromkeys(facts[0],"keyword")}}
    docs=[{"_source":r} for r in facts]
    result=Module().normalize_pages(MetricDefinition("joint","elapsed_duration_audit",params=opts),[docs],context)
    a,b=result["duration_joint_rows"]
    assert (a["observed"],a["fragment_count"],a["fragment_unmatched"],a["fragment_status_unknown"])==(3,2,1,1)
    assert (a["start_known"],a["start_minute_matches"],a["end_known"],a["end_minute_matches"])==(2,1,2,1)
    assert b["region"]=="未公开组 001" and b["fragment_unmatched"] is None and b["start_minute_matches"]==0
    assert b["end_minute_matches"] is None and b["end_unknown"]==2
    wire=json.dumps(result,ensure_ascii=False)
    assert not any(s in wire for s in ("私下地区","长些的词","202601","未检查","region_rows","_source"))
    assert set(describe("elapsed_duration_audit",opts)["rowSets"])=={"duration_joint_rows"}
    old=Module().normalize_pages(MetricDefinition("old","elapsed_duration_audit",params=common),[docs],context)
    assert "region_rows" in old and "duration_joint_rows" not in old


def test_stage_quality_axis_extensions_on_frozen_synthetic_source(tmp_path, monkeypatch):
    import csv
    from terminator.config.profile import read_profile
    from terminator.render.ledger_reconciliation import definitions_of

    recipe = Path(__file__).resolve().parents[1]/"profiles"/"legacy_es_quality_794"
    monkeypatch.syspath_prepend(str(recipe))
    from seed import FIELDS, rows
    from workbook_800 import stage

    profile = tmp_path/"profiles"/"isolated_workbook"
    profile.parent.mkdir()
    stage(profile)
    cfg=read_profile(str(profile))
    data={**cfg["data"],"engine":"duckdb","dataset_id":dataset.new_id()}
    data.pop("es_index")
    filename=tmp_path/"sample.csv"
    with filename.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,FIELDS)
        w.writeheader()
        w.writerows([*rows(),*rows(append=True)])
    dataset.import_local(profile,data,filename,replace=False,expected=0)
    ids = {
        "q_region_category_month_slot": ["region","geo_category","@month","@slot"],
        "q_region_category_month_slot_theme": ["region","geo_category","@month","@slot","theme"],
        "q_theme_slot": ["theme","@slot"],"q_category_slot":["geo_category","@slot"],
        "q_weekday":["@weekday"],"q_day":["@day"],"q_region_category_month":["region","geo_category","@month"],"q_theme":["theme"],
    }
    defs=definitions_of(cfg)
    assert {k:defs[k]["duration_quality_axes"] for k in ids}==ids
    context={"data_profile":data,"profile_path":str(profile)}
    out=execute_metrics(None,tuple(ids),list(defs.values()),context)
    fact=out["q_region_category_month_slot"]["quality_detail_rows"]
    row=next(r for r in fact if [r[f"axis{i}"] for i in range(1,5)]==["北","设施","2026-01","00:00–06:00"])
    assert (row["count"],row["valid_duration"],row["overdue"],row["valid_score"],row["low_score"])==(2,2,0,2,2)
    assert row["overdue_pct"]==0 and row["low_score_pct"]==100
    partial=next(r for r in out["q_region_category_month"]["quality_detail_rows"]
                 if (r["axis1"],r["axis2"],r["axis3"])==("南","设施","2026-02"))
    assert partial["count"]==1 and partial["valid_duration"]==partial["valid_score"]==0
    assert partial["overdue_pct"] is None and partial["mean_score"] is None and partial["mean_hours"] is None
    assert next(r for r in out["q_day"]["quality_detail_rows"] if r["axis1"] is None)["count"]==1
    for key,axes in ids.items():
        result=out[key]
        assert not (result.get("_error") or result.get("mock") or result.get("approximate"))
        # The portable offline scan does not carry the distinct, native-ES
        # producer stamp; prove the seeded scope independently via all counts.
        got=result["quality_detail_rows"]
        assert all(all(f"axis{i}" in r for i in range(1,len(axes)+1)) for r in got)
        assert tuple(sum(r[col] for r in got) for col in ("count","valid_score","low_score","valid_duration","overdue"))==(10,7,4,6,2)
