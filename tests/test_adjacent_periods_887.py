from __future__ import annotations

from collections import defaultdict
from importlib import import_module
from io import BytesIO
from pathlib import Path
from time import monotonic,sleep
from urllib.parse import quote

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from scripts.seed_adjacent_periods_887 import TARGET,SHEET,comparison,fixture,records,seed,write_csv
from terminator.analysis.metrics.result_contract import composition_coverage,composition_fields,describe
from terminator.analysis.metrics.standalone.adjacent_periods import Plan,alignment,check_binding,ROWS,SUMMARY
from terminator.config.profile import read_profile
from terminator.data import dataset


def inputs(facts,report,unit="件"):
    def pack(rows): return {"items":rows,"complete":True,"approximate":False,"groups":len(rows)}
    def fact(p,s,d,v): return dict(period=p,site=s,device=d,quantity=v)
    def receipt(p,s,v): return dict(period=p,site=s,receipts=1,reported=v)
    return {"facts":{**pack([fact(*r) for r in facts]),"units":{"quantity":unit}},
            "reporting":pack([receipt(*r) for r in report])}


def test_natural_periods_cross_year_and_zero_without_using_another_site():
    plan=Plan.parse(comparison())
    f=[("2025-12","A","007",9),("2026-01","A","007",0),("2026-02","B","007",4),
       ("2026-02","A","007",0)]
    r=[(p,s,1) for p in ("2025-12","2026-01","2026-02") for s in ("A","B")]
    values=alignment(plan,inputs(f,r))
    mapped={(row["current_month"],row["site"],row["device"]):row for row in values[ROWS]}
    assert [(v["before"],v["after"],v["delta_pct"],v["state"]) for v in mapped.values()]==[
        (9,0,-100,"cleared"),(0,0,None,"unchanged_zero"),(0,4,None,"first_seen")]
    assert mapped["2026-01","A","007"]["previous_month"]=="2025-12"
    one=alignment(plan,inputs(f[:1],r[:2]))
    assert one["status"]=="empty" and not one[ROWS] and not one[SUMMARY]
    composed=composition_fields(describe("period_decomposition",comparison()),ROWS)
    assert set(composed)=={"site","device","current_month","before","after","delta","delta_pct"}
    assert composition_coverage(values,ROWS)=="complete"


def test_missing_month_is_not_bridged_and_zero_threshold_is_strict():
    plan=Plan.parse(comparison())
    f=[("2026-02","A","x",8),("2026-03","A","x",10),("2026-05","A","x",25)]
    r=[(p,"A",1) for p in ("2026-02","2026-03","2026-05")]
    result=alignment(plan,inputs(f,r))[ROWS]
    assert [row["current_month"] for row in result]==["2026-03","2026-04","2026-05"]
    assert result[0]["delta_pct"]==25 and not result[0]["flagged"]
    assert result[1]["after"] is None and result[2]["before"] is None
    assert result[1]["after_reporting"]==result[2]["before_reporting"]=="no_receipt"


@pytest.mark.parametrize("patch,phrase",[
    (lambda x:x["facts"].update(complete=False),"裁剪"),
    (lambda x:x["facts"].update(groups=7),"实际分组行数"),
    (lambda x:x["facts"].update(units={"quantity":"人"}),"单位"),
    (lambda x:x["facts"].update(version=2),"运行快照"),
    (lambda x:x["facts"]["items"][1].update(device=""),"联合键"),
    (lambda x:x["facts"]["items"][1].update(period="2026-2"),"YYYY-MM"),
    (lambda x:x["facts"]["items"][1].update(period="2026-01"),"重复"),
    (lambda x:x["reporting"]["items"][1].update(receipts=2),"唯一"),
    (lambda x:x["reporting"]["items"][1].update(reported=None),"非负数值"),
    (lambda x:x["reporting"].update(rowset_coverage={"items":"denied"}),"完整证据"),
])
def test_source_proof_is_fail_closed(patch,phrase):
    value=inputs([("2026-01","A","x",3),("2026-02","A","x",0)],
                 [("2026-01","A",1),("2026-02","A",1)])
    patch(value)
    with pytest.raises(ValueError,match=phrase):
        alignment(Plan.parse(comparison()),value)


def test_check_published_grain_and_receipt_scope():
    from terminator.analysis.metrics.standalone.result_key_join import check_binding as join_check

    defs={m["id"]:m for m in fixture("ds_unused")["metrics"]["metrics"]}
    check_binding(comparison(),defs)
    with pytest.raises(ValueError,match="完整粒度"):
        check_binding({**comparison(),"adjacent_keys":["site"]},defs)
    with pytest.raises(ValueError,match="相同单位"):
        check_binding({**comparison(),"adjacent_unit":"人"},defs)
    with pytest.raises(ValueError,match="完整粒度"):
        check_binding(comparison(),{**defs,"monthly_observations":{**defs["monthly_observations"],"limit":1}})
    mismatched=[{"key":"site","field":"different_site"},{"key":"period","field":"period"}]
    with pytest.raises(ValueError,match="源口径"):
        check_binding(comparison(),{**defs,"monthly_receipts":{**defs["monthly_receipts"],"dimensions":mismatched}})
    join_check({"id":"reuse","module":"result_key_join","inputs":{"left":TARGET,"right":"monthly_again"},
        "join_left_rows":ROWS,"join_right_rows":"items","join_keys":["p","s","d"],
        "join_left_keys":["current_month","site","device"],"join_right_keys":["period","site","device"],
        "join_left_columns":["after=after"],"join_right_columns":["quantity=reference"]},
        {TARGET:comparison(),"monthly_again":defs["monthly_observations"]})


def _reference(vals):
    # Independent roll-up of synthetic input records, then explicit adjacent test pairs.
    facts=defaultdict(int)
    keys=set()
    report={}
    for _,kind,s,d,p,flag,amount in vals:
        if kind=="fact":
            facts[p,s,d]+=amount
            keys.add((p,s,d))
        else:
            report[p,s]=flag
    result={}
    for old,new in zip(("2026-02","2026-03"),("2026-03","2026-04"),strict=True):
        for s,d in {(s,d) for p,s,d in keys if p in (old,new)}:
            l=facts[old,s,d] if report.get((old,s))==1 else None
            r=facts[new,s,d] if report.get((new,s))==1 else None
            result[new,s,d]=(l,r,None if l is None or r is None else r-l)
    return result


def test_real_duckdb_saved_plan_full_xlsx_and_body_plus_late_correction(tmp_path,monkeypatch):
    profile=tmp_path/"profiles"/"adjacent_887"
    seed(profile,2000,include_comparison=False)
    app=import_module("terminator.api.app")
    monkeypatch.setattr(app,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(app,"REPO_ROOT",tmp_path)
    metric=comparison()
    cfg=read_profile(str(profile))
    with TestClient(app.create_app()) as client:
        req=client.post("/api/profiles/adjacent_887/metrics",
                        json={"id":TARGET,"module":"period_decomposition","inputs":metric["inputs"],
                              "params":{k:v for k,v in metric.items() if k.startswith("adjacent_")}})
        assert req.status_code==201,req.text
        opened=client.get("/api/profiles/adjacent_887").json()
        stored=opened["parts"]["metrics"]["metrics"][-1]
        assert stored["inputs"]==metric["inputs"] and stored["adjacent_keys"]==["site","device"]

        def preview():
            out=client.post("/api/metrics/preview",json={"profile":profile.name,"metric":stored})
            assert out.status_code==200 and not out.json()["mock"],out.text[:800]
            return out.json()["data"]

        first=preview()
        actual={(r["current_month"],r["site"],r["device"]):(r["before"],r["after"],r["delta"]) for r in first[ROWS]}
        expected=_reference(list(records(2000)))
        assert actual==expected and len(actual)==4008
        small={(r["current_month"],r["site"],r["device"]):r for r in first[ROWS] if r["site"]!="C"}
        assert [(small[p,"A","x"]["delta_pct"],small[p,"A","x"]["flagged"]) for p in ("2026-03","2026-04")]==[(50,True),(-100,True)]
        assert small["2026-04","A","x"]["state"]=="cleared"
        assert small["2026-03","A","y"]["state"]=="first_seen" and small["2026-03","A","y"]["delta_pct"] is None
        assert small["2026-04","A","y"]["delta_pct"]==25 and not small["2026-04","A","y"]["flagged"]
        assert all(small[p,"B","x"]["flagged"] is None for p in ("2026-03","2026-04"))
        assert sum(r["group_count"] for r in first[SUMMARY])==4008
        start=client.post("/api/reports/run",json={"profile":profile.name})
        assert start.status_code==200,start.text
        job=start.json()["jobId"]
        deadline=monotonic()+55
        while True:
            state=client.get(f"/api/reports/jobs/{job}").raise_for_status().json()
            if state["status"] not in ("queued","running") or monotonic()>deadline: break
            sleep(.1)
        assert state["status"]=="done",state.get("error") or state
        products={}
        for file in state["outputs"]:
            loc=file["name"]
            response=client.get(f"/api/reports/jobs/{job}/files/{quote(loc)}").raise_for_status()
            products[Path(loc).suffix]=response.content
        assert {".docx",".xlsx",".md"}<=products.keys()
        updated=tmp_path/"correction.csv"
        write_csv(updated,records(2000,corrected=True,fifth=True))
        assert dataset.import_local(profile,cfg["data"],updated,replace=True,expected=1)["dataset"]["version"]==2
        assert client.get("/api/profiles/adjacent_887").status_code==200
        newer={(r["current_month"],r["site"],r["device"]):r for r in preview()[ROWS]}
        assert newer["2026-03","B","x"]["state"]=="cleared" and newer["2026-03","B","x"]["delta_pct"]==-100
        assert newer["2026-04","B","x"]["state"]=="first_seen" and newer["2026-04","B","x"]["delta_pct"] is None
        assert newer["2026-05","A","x"]["state"]=="first_seen"

    book=load_workbook(BytesIO(products[".xlsx"]),read_only=True,data_only=True)
    try:
        cells=list(book[SHEET].values)
        body=[r for r in cells if r[0] in ("A","B","C")]
        assert len(body)==len(actual)
        assert {(r[2],r[0],r[1]):tuple(r[3:6]) for r in body}==actual
        assert {r[1] for r in body if r[0]=="C"}=={f"{i:05}" for i in range(2000)}
    finally:
        book.close()
    doc=Document(BytesIO(products[".docx"]))
    visible=[[c.text for c in r.cells] for t in doc.tables for r in t.rows if r.cells[0].text=="A"]
    assert len(visible)==6 and any(r[1:7]==["x","2026-04","15","0","-15","-100"] for r in visible)
    assert "A 园区关键行" in products[".md"].decode()
    print(f"Real DuckDB job={job} rowsets={len(actual)} body={len(visible)} XLSX={len(products['.xlsx'])} bytes")
