from copy import deepcopy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api import metric_scope_routes as routes
from terminator.api.metric_scope_migration import Plan, observations
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile

OLD={"id":"old","total":3,"items":[{"region":"甲","flagged":2},{"region":"乙","flagged":1}],
     "fullMeasureTotals":{"flagged":3}}
NEW={"id":"formal","duration_totals":{"overdue":1},"region_rows":[{"key":"甲","overdue":1},{"key":"乙","overdue":0}]}
MAP={"fullMeasureTotals.flagged":"duration_totals.overdue","items[].region":"region_rows[].key",
     "items[].flagged":"region_rows[].overdue"}


def fixture():
    cols=[{"key":"region","label":"地区"},{"key":"flagged","label":"超时量"}]
    def table(title,type="table",**kw):
        return {"type":type,"title":title,"metric":"old","rows":"items","columns":cols,**kw}
    return {
      "data":{"engine":"elasticsearch","es_index":"synthetic"},
      "metrics":{"metrics":[{"id":"old","module":"aggregate"},{"id":"formal","module":"elapsed_duration_audit"},
        {"id":"summary","module":"chapter_summary","inputs":{"数字":"old"},"pick":{"数字":["fullMeasureTotals.flagged"]},"prompt":"按给定字段整理判断"}]},
      "report":{"title":"口径","chapters":[{"id":"c","number":1,"title":"总计","sections":[
          {"id":"s","title":"期间","renderer":"table_section","metrics":["old","summary"]}]}]},
      "render":{"content_templates":{"chapter_overviews":{"c":"本期 {old::fullMeasureTotals.flagged} 条"},
        "sections":{"s":{"blocks":[table("按地区"),table("故意保留的旧口径"),
            {"type":"chart","title":"地区图","metric":"old","rows":"items","label":"region","value":"flagged"},
            {"type":"text","title":"绑定正文","text":"经核对：{{old::fullMeasureTotals.flagged:int}}条"},
            {"type":"findings","items":[{"metric":"old","text":"正式 {fullMeasureTotals.flagged}条"},
              {"metric":"summary","text":"{text}"},{"text":"超时固定有 3 条，均由故障引发"}]},
            table("专用",table_view={"mode":"fixed"}),
            table("当前与原独立回读",verify_with_ledger="只读")]}}},
        "ledgers":{"one":{"metric":"old","sheets":[{"sheet_name":"地区明细","rows":"items","columns":cols}]}},
      },
    }


def plan(config=None):
    return Plan(config or fixture(),"old","formal","超时","原预计算、全部记录","结单且时间有效、严格超过24小时",MAP,
                (observations(OLD),observations(NEW)))


def test_preview_switches_exact_paths_not_names_numbers_or_templates():
    cfg=fixture()
    before=deepcopy(cfg)
    p=plan(cfg)
    assert {x.area for x in p.uses if x.edits} >= {"章节概要","正文表","图表","正文引用","发现","Excel 台账","模型摘要上游"}
    assert any(x.area=="人工待核" for x in p.uses)
    assert sum(not x.edits and x.area=="正文表" for x in p.uses)==2
    keep=[x.id for x in p.uses if "故意保留" in x.label]
    chosen=[x.id for x in p.uses if x.edits and x.id not in keep]
    out=p.apply(chosen,keep)
    assert not (cfg != before)
    assert set(out)=={"metrics","report","render"}
    assert out["report"]["chapters"][0]["sections"][0]["metrics"] == ["old","summary","formal"]
    assert "formal::duration_totals.overdue" in out["render"]["content_templates"]["chapter_overviews"]["c"]
    blocks=out["render"]["content_templates"]["sections"]["s"]["blocks"]
    assert (blocks[0]["metric"],blocks[0]["rows"],blocks[0]["columns"][-1]["key"])==("formal","region_rows","overdue")
    assert blocks[1]["metric"]=="old" and blocks[5]["metric"]=="old" and blocks[6]["metric"]=="old"
    assert (blocks[2]["metric"],blocks[2]["rows"],blocks[2]["label"],blocks[2]["value"])==("formal","region_rows","key","overdue")
    assert "{{formal::duration_totals.overdue:int}}条" in blocks[3]["text"]
    assert blocks[4]["items"][0]["text"]=="正式 {formal::duration_totals.overdue}条"
    assert blocks[4]["items"][1:]==before["render"]["content_templates"]["sections"]["s"]["blocks"][4]["items"][1:]
    assert out["metrics"]["metrics"][2]["inputs"]=={"数字":"formal"}
    assert out["metrics"]["metrics"][2]["pick"]=={"数字":["duration_totals.overdue"]}
    assert out["render"]["ledgers"]["one"]["metric"]=="formal"
    assert out["render"]["metric_scope_migrations"]["超时"]["comparisons"]==keep
    assert all(x.id not in chosen for x in plan({**cfg,**out}).uses if x.id in keep)


def test_only_bound_visible_shapes_are_eligible():
    bad=deepcopy(NEW)
    bad["region_rows"][0]["overdue"]="1"
    sample=observations(bad)
    assert "region_rows[].overdue" not in sample
    p=Plan(fixture(),"old","formal","超时","甲","乙",MAP,(observations(OLD),sample))
    assert not any(x.edits for x in p.uses if x.area in {"正文表","Excel 台账","图表"})
    assert p.apply([x.id for x in p.uses if x.edits],[])["render"]["content_templates"]["chapter_overviews"]["c"]=="本期 {formal::duration_totals.overdue} 条"
    with pytest.raises(ValueError,match="预览"):
        p.apply(["report.chapters.0"],[])
    assert observations({"status":"failed","value":8})=={}


def test_multi_file_replace_rolls_back_byte_for_byte(tmp_path,monkeypatch):
    target=tmp_path/"scope"
    target.mkdir()
    cfg=fixture()
    write_profile(target,cfg)
    expected={file.name:file.read_bytes() for file in target.iterdir()}
    actual=routes.revisions.atomic_write
    def failure(path,*data,**kw):
        if path.name.startswith("render."):
            raise OSError("模拟写入第二个配置失败")
        return actual(path, *data, **kw)
    monkeypatch.setattr(routes.revisions,"atomic_write",failure)
    with pytest.raises(OSError,match="模拟"):
        routes.replace_parts(target,{"report":{**cfg["report"],"title":"不应写入"},
                                    "render":{"content_templates":{}}},lambda:None)
    assert {file.name:file.read_bytes() for file in target.iterdir()}==expected


def test_preview_selection_revision_and_dataset_are_bound(tmp_path,monkeypatch):
    target=tmp_path/"scope"
    target.mkdir()
    write_profile(target,fixture())
    revision=["r1"]
    data_rev=[["index",1,3]]
    real_calls=[]
    monkeypatch.setattr(routes.revisions,"revision",lambda *a:data_rev[0])
    def observed(_name,m,**kwargs):
        assert kwargs["allow_llm"] is False
        real_calls.append(m["id"])
        return OLD if m["id"]=="old" else NEW
    monkeypatch.setattr(routes.modules,"run_metric_preview",observed)
    app=FastAPI()
    app.include_router(routes.metric_scope_router(tmp_path,lambda _:revision[0]))
    client=TestClient(app)
    url="/api/profiles/scope/metric-scopes"
    common={"old":"old","official":"formal","concept":"超时","oldBasis":"旧3","officialBasis":"新1","revision":"r1"}
    assert client.get(url).json()["registrations"]==[]
    a=client.post(url+"/preview",json=common)
    assert a.status_code==200,a.text
    b=client.post(url+"/preview",json={**common,"proof":a.json()["proof"],
                                       "fields":[{"old":k,"new":v} for k,v in MAP.items()]})
    assert b.status_code==200,b.text
    assert real_calls==["old","formal"]
    chosen=[x["id"] for x in b.json()["uses"] if x["state"]=="ready"]
    request={"revision":"r1","preview":b.json()["preview"],"switch":chosen}
    assert client.post(url+"/apply",json={**request,"switch":["made-up"]}).status_code==400
    revision[0]="r2"
    assert client.post(url+"/apply",json=request).status_code==409
    revision[0]="r1"
    data_rev[0]=["index",2,4]
    assert client.post(url+"/apply",json=request).status_code==409
    data_rev[0]=["index",1,3]
    assert client.post(url+"/apply",json=request).status_code==200
    assert read_profile(str(target))["render"]["ledgers"]["one"]["metric"]=="formal"
    assert client.post(url+"/apply",json=request).status_code==409


def declared_projection_fixture():
    from terminator.analysis.metrics.result_contract import describe

    old = {"id":"old","module":"aggregate","dimensions":[
        {"key":"period","field":"month"},{"key":"area","field":"region"}],
        "measures":[{"key":"amount","field":"old_amount","op":"sum","unit":"件"}]}
    new = {"id":"current","module":"aggregate","dimensions":[
        {"key":"new_period","field":"month"},{"key":"new_area","field":"region"}],
        "measures":[{"key":"new_amount","field":"official_amount","op":"sum","unit":"件"}]}
    fields = describe("aggregate",old)["rowSets"]["items"]
    chosen = [{"key":key,**spec} for key,spec in fields.items()]
    first = {"id":"one","title":"第一层投影","module":"result_projection","inputs":{"source":"old"},
             "row_set":"items","projection_columns":chosen}
    second = {"id":"two","title":"第二层绑定","module":"result_projection","inputs":{"source":"one"},
              "row_set":"rows","projection_columns":deepcopy(chosen)}
    cfg = {"metrics":{"metrics":[old,new,first,second]},"report":{"chapters":[]},
           "render":{"ledgers":{"result":{"metric":"two","sheets":[{"sheet_name":"月报","rows":"rows",
                     "columns":[{"key":"period","label":"月份"},{"key":"area","label":"地区"},
                                {"key":"amount","label":"数量"}]}]}}}}
    mapping = {f"items[].{key}":f"items[].new_{key}" for key in fields}
    return cfg,mapping


def test_scope_rebind_preserves_declared_output_ids_and_actual_downstream_values():
    from terminator.analysis.metrics.standalone.result_projection import Module
    from terminator.config.schema import MetricDefinition

    cfg,mapping = declared_projection_fixture()
    before = deepcopy(cfg)
    raw = {"items":[{"new_period":"2026-02","new_area":"北","new_amount":0},
                    {"new_period":"2026-02","new_area":"南","new_amount":7}],"complete":True}
    former = {"items":[{"period":"2026-02","area":"北","amount":9}],"complete":True}
    plan = Plan(cfg,"old","current","数量","初筛","核定",mapping,(observations(former),observations(raw)))
    use, = [entry for entry in plan.uses if entry.area=="派生指标上游"]
    assert use.edits and "第二层绑定" in use.detail
    assert cfg==before
    out = plan.apply([use.id],[])
    assert cfg==before
    first,second = out["metrics"]["metrics"][2:]
    assert first["inputs"]=={"source":"current"}
    assert [c["source_key"] for c in first["projection_columns"]]==["new_period","new_area","new_amount"]
    assert second==before["metrics"]["metrics"][3]
    assert out["render"]["ledgers"]==before["render"]["ledgers"]
    def run(item,source):
        params={key:item[key] for key in ("row_set","projection_columns")}
        metric=MetricDefinition(item["id"],item["module"],params=params,inputs=item["inputs"])
        return Module().normalize(metric,None,{"metric_inputs":{"source":source}})
    result=run(second,run(first,raw))
    assert result["rows"]==[{"period":"2026-02","area":"北","amount":0},
                            {"period":"2026-02","area":"南","amount":7}]
    assert result["units"]=={"amount":"件"}


def test_scope_rebind_cannot_use_a_visible_internal_field_or_unavailable_result():
    cfg,mapping = declared_projection_fixture()
    former = observations({"items":[{"period":"2026-02","area":"北","amount":9}]})
    raw = {"items":[{"new_period":"2026-02","new_area":"北","new_amount":0,"staff_code":5}]}

    for fields,sample,expected in (
        ({**mapping,"items[].amount":"items[].staff_code"},observations(raw),"未声明为可公开"),
        (mapping,observations({**raw,"rowset_coverage":{"items":"denied"}}),"未授权"),
    ):
        # The existing report-wide UI may still list observed fields for its old operations;
        # that list never grants declaration-based projection permission.
        assert "items[].staff_code" in sample
        p=Plan(cfg,"old","current","数量","初筛","核定",fields,(former,sample))
        use,=[entry for entry in p.uses if entry.area=="派生指标上游"]
        assert not use.edits and expected in use.detail
        with pytest.raises(ValueError, match="不能自动替换"):
            p.apply([use.id],[])
