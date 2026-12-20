from __future__ import annotations

import importlib.util
import io
import json
from collections import Counter
import time
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pytest import approx

from terminator.config.profile import read_profile

BASE = "/api/profiles/synthetic_inspection"


def recipe():
    path = Path(__file__).resolve().parents[1] / "profiles" / "synthetic_inspection" / "seed.py"
    spec = importlib.util.spec_from_file_location("dat_inspection_fixture", path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def read_sheets(client, profile="synthetic_inspection", archive=None):
    # source_detail explicitly rejects caller date overrides: the current
    # saved scope, not matching dates supplied by the caller, is authorised.
    result = client.post("/api/reports/run", json={"profile":profile})
    assert result.is_success, result.text
    job = result.json()["jobId"]
    start = time.monotonic()
    while time.monotonic() - start < 25:
        status=client.get(f"/api/reports/jobs/{job}").raise_for_status().json()
        if status["status"] not in {"queued","running"}:
            break
        time.sleep(.05)
    assert status["status"]=="done" and not status.get("mock"), status.get("error") or status.get("message") or status
    outputs={}
    for item in status["outputs"]:
        name=item.get("name") or item.get("filename")
        ext=Path(name).suffix
        if ext in (".docx",".xlsx") or (archive and ext in (".md",".html")):
            outputs[ext]=client.get(f"/api/reports/jobs/{job}/files/{quote(name)}").raise_for_status().content
    assert {".xlsx",".docx"} <= set(outputs)
    if archive:
        archive.mkdir(parents=True, exist_ok=False)
        for ext, body in outputs.items():
            (archive/f"formal{ext}").write_bytes(body)
        (archive/"job.json").write_text(json.dumps(status,ensure_ascii=False),encoding="utf-8")
    return load_workbook(io.BytesIO(outputs[".xlsx"])), Document(io.BytesIO(outputs[".docx"]))


def change_ledger(client, target):
    active=read_profile(str(target))["render"]["ledgers"]
    fact=active["inspection_reading_source"]["sheets"][0]
    fact["sheet_name"]="新巡检分组"
    cols=fact["columns"]
    # Move both columns used by the conditional sum. Its source is a stable
    # sheet ID, not the title or old column coordinate.
    fact["columns"]=[cols[-1],cols[0],*cols[3:5],*cols[1:3]]
    assert len(fact["columns"])==len(cols)
    sheet=active["inspection_main"]["sheets"][0]
    sheet["sheet_name"]="新巡检宽表"
    saved=client.put(BASE+"/ledgers",json={"ledgers":active,"replace":True})
    assert saved.is_success, saved.text
    reread=client.get(BASE+"/ledgers").raise_for_status().json()["ledgers"]
    cfg=next(row for row in reread if row["key"]=="inspection_reading_source")["sheets"][0]
    assert cfg["sheetName"]=="新巡检分组" and cfg["columns"][0]["key"]=="reading_sum"
    assert cfg["options"]["reconciliation_id"]=="source_readings"


def verify(book, document, expected, *, changed):
    wide_name="新巡检宽表" if changed else "设备巡检宽表"
    source_name="新巡检分组" if changed else "分组数据"
    assert book.sheetnames[:2]==["业务目录","目录"]
    directory=book["业务目录"]
    assert directory["A2"].hyperlink.location==f"'{wide_name}'!A3"
    assert directory["B2"].value==len(expected["wide"])
    internal=[sheet for sheet in book.worksheets if sheet.title.startswith(source_name)]
    assert len(internal)==(4 if changed else 2)
    assert all(s.sheet_state=="hidden" for s in internal)
    assert all(source_name not in str(c.value) for c in directory["A"])
    facts=list(book[wide_name].values)
    assert facts[2][4]==facts[2][6]=="样本"
    assert book[wide_name].freeze_panes=="A4"
    for row, oracle in zip(sorted(facts[3:],key=lambda r:(r[2],r[0],r[1])),expected["wide"],strict=True):
        assert row==tuple(oracle[i] for i in (1,2,0,3,4,6,9,8,7,10,11))
    out=book["数字勾稽"]
    assert out["B2"].value==expected["total"] and out["D2"].value=="=C2-B2"
    assert out["B3"].value==4 and out["D3"].value=="=C3-B3"
    assert f"'{source_name}'!${'A' if changed else 'F'}$2:" in out["C3"].value
    assert "SUMIFS" in out["C3"].value and " (续2)'!" in out["C3"].value
    assert "'业务期总览'" in out["C4"].value and "-SUM(" in out["C4"].value
    q=list(book["时点范围总计"].values)[1]
    assert q==tuple(expected["quality"][k] for k in
                    ("count","completed","valid_duration","overdue","time_equal","time_reversed","time_invalid",
                     "time_missing","valid_score","low_score"))
    detail=list(book["起止时点与业务期间"].values)[1:]
    assert tuple(sum(row[i] for row in detail) for i in (3,4,5,6,7,8,9))==(
        q[0],q[2],q[3],q[4],q[5],q[6],q[8])
    reversed_in_january=next(r for r in detail if r[:3]==("2026-01","EAST","Fan"))
    assert (reversed_in_january[3],reversed_in_january[7])==(1,1)
    assert list(book["业务期总览"].values)[1:]==[tuple(p) for p in expected["monthly"]]
    reading = list(book["全期读数独立口径"].values)[1]
    assert reading == approx(expected["reading"], abs=.005)
    pivot = list(book["站点业务期动态列"].values)
    assert pivot[0][2] == "2026-01 · 笔数"
    if changed:
        assert pivot[0][3] == "2026-02 · 笔数"
        assert pivot[-1][2:4] == (6, 4)
        adjacent = list(book["相邻期类型变化"].values)
        assert ("2026-02","WEST","Fan",1,None,None,None,"仅上期") in adjacent
        assert ("2026-02","EAST","Pump",2,2,0,0,"可比") in adjacent
        assets = list(book["设备身份与名称"].values)
        assert ("2026-02","EAST","007","East-Renamed",2) in assets
        assert ("2026-02","WEST","007","West-A",1) in assets
        shares = list(book["类型站点双口径"].values)
        east_pump = next(row for row in shares if row[:2] == ("Pump","EAST"))
        assert east_pump[2:] == approx((4,400/7,400/6,20/21))
        head = next(row for row in book["类型集中度"].values if row[0] == "Pump")
        assert head[:4] == ("Pump","EAST",4,100) and head[4] == approx(25/49)
    else:
        assert all(not str(col).startswith("2026-02") for col in pivot[0])
    assert list(book["全期精确巡检号"].values)[1:]==[(10,9,1,0) if changed else (6,6,0,0)]
    assert list(book["逐期精确巡检号"].values)[1:]==(
        [("2026-01",6,6,0),("2026-02",3,3,1)] if changed else [("2026-01",6,6,0)])
    assert list(book["脱敏词表总体"].values)[1:]==(
        [(10,2,8,1,2,5)] if changed else [(6,1,5,1,1,3)])
    positions = list(book["脱敏词位分层"].values)
    assert ("2026-01","WEST","Pump",1,1,2) in positions
    assert ("2026-01","WEST","Pump",2,1,1) in positions
    if changed:
        assert ("2026-02","EAST","Fan",1,None,None) in positions
    assert not any("sensor" in str(row) for row in positions)
    anomalies = list(book["组合异常状态"].values)[2:]
    result = {row[:2]: row[2:] for row in anomalies}
    if changed:
        assert result["WEST","Pump"][:4] == (2,1,-1,-50)
        assert result["WEST","Pump"][4] == "fall"
        assert result["EAST","Pump"][4] == "below_threshold"
    assert result["WEST","Fan"][1] is None and result["WEST","Fan"][-1] == "not_evaluated"
    rates = {row[:3]: row[3] for row in list(book["明示标记命中率"].values)[1:]}
    assert rates["2026-01","EAST","Fan"] is None  # no recorded denominator
    assert rates["2026-01","WEST","Fan"] == 0    # known denominator, no yes
    # Independent Word check for a shared row; #858 also reads the actual
    # narrative, numbers, drawings and native table layout.
    assert any([r.cells[0].text,r.cells[1].text,r.cells[2].text] == ["2026-01","EAST","Pump"]
               for table in document.tables for r in table.rows if len(r.cells)>=3)


def test_synthetic_inspection_archive_append_and_official_download(tmp_path, monkeypatch):
    src=recipe()
    output=tmp_path/"fixture"
    src.generate(output)
    bundle=output/"synthetic_inspection.zip"
    with ZipFile(bundle) as zip_file:
        assert set(zip_file.namelist())=={"synthetic_inspection/"+p+".yaml" for p in ("data","metrics","report","render")}
        assert "dataset_id" not in zip_file.read("synthetic_inspection/data.yaml").decode()
    root=tmp_path/"profiles"
    with client_in(tmp_path,monkeypatch) as client:
        import_zip(client,bundle)
        target=root/"synthetic_inspection"
        upload_batch(client,BASE,output/"initial.csv")
        detail_grant(client,target)
        evidence=publish_material(client,output/"feedback-v1.csv",mode="feedback",
                                  fields=src.FEEDBACK_FIELDS,version=1,title="合成巡检回执")
        dictionary=publish_material(client,output/"classification-v1.csv",mode="classification",
                                    fields=src.CLASSIFICATION_FIELDS,version=1,title="合成分类字典")
        manual=publish_material(client,output/"review-v1.csv",mode="review",fields=src.REVIEW_FIELDS,
                                version=1,title="合成人工复核")
        bind_materials(client,target,evidence,dictionary,manual)
        # Capture an independently checked old manual basis without a second
        # formal generation. This preview contains no original source rows.
        definitions=read_profile(str(target))["metrics"]["metrics"]
        saved={item["id"]:item for item in definitions}
        old=metric_trial(client,target.name,saved["inspection_manual_review"])
        basis=next(r for r in old["rows"] if (r["period"],r["kind"],r["ref"])==("2026-01","WEST","Pump"))
        assert basis["evidence_state"]=="有本期事实" and basis["fact_value"]==2 and basis["fact_basis"]
        locked=tmp_path/"review-lock.csv"
        src.write_rows(locked,src.REVIEW_FIELDS,((*src.REVIEW_V1[0][:4],"是",basis["fact_basis"]),))
        publish_material(client,locked,mode="review",fields=src.REVIEW_FIELDS,version=2,
                         source=manual,title="合成人工复核")
        upload_batch(client,BASE,output/"append.csv")
        publish_material(client,output/"feedback-v2.csv",mode="feedback",fields=src.FEEDBACK_FIELDS,
                         version=2,source=evidence,title="合成巡检回执")
        publish_material(client,output/"classification-v2.csv",mode="classification",
                         fields=src.CLASSIFICATION_FIELDS,version=2,source=dictionary,title="合成分类字典")
        # Change a dedicated review metric, not the source shared with #858.
        revised=client.post(BASE+"/metrics",json={"id":"inspection_review_facts","module":"aggregate",
            "expected_metric":json.dumps(saved["inspection_review_facts"]),
            "analysis":{"dimensions":[{"key":k,"field":k} for k in ("period","site","device_type")],
                        "measures":[{"key":"review_count","op":"count","unit":"条",
                                     "where":[{"field":"status","op":"eq","value":"complete"}]}]}})
        assert revised.status_code==201,revised.text
        change_ledger(client,target)
        delivered=tmp_path/"delivered"/"appended"
        b,doc=read_sheets(client,archive=delivered)
        print("shared inspection job:",json.loads((delivered/"job.json").read_text())["id"],flush=True)
        verify_delivered_inspection(delivered,b,doc,src,basis["fact_basis"])
        # Check the authorised evidence cannot be read from a different real
        # local Profile without regenerating the second industry's workbooks.
        unrelated=tmp_path/"other"
        src.generate_library(unrelated)
        import_zip(client,unrelated/"synthetic_library.zip")
        denied=client.get(f"/api/profiles/synthetic_library/auxiliary-evidence/version/{evidence}/1",
                          params={"mode":"feedback"})
        assert denied.status_code==400 and "rows" not in denied.json()


def verify_delivered_inspection(delivered,b,doc,src,original_basis):
    verify(b,doc,src.EXPECTED["appended"],changed=True)
    verify_original_and_similar(b,src,appended=True)
    verify_exact_groups(b,src,appended=True)
    directions={r[0]:r[1:] for r in list(b["动作覆盖与假设"].values)[1:]}
    assert directions["marker"]==(3,2,1,0,0,None)
    assert directions["completed"]==(8,2,4,1,.5,None)
    assert list(b["动作合计与回执"].values)[1]==(10,9,2,"未接入",None)
    for ext in ("docx","xlsx","md","html"):
        assert (delivered/f"formal.{ext}").stat().st_size>0
    for ext in ("md","html"):
        assert "I001" not in (delivered/f"formal.{ext}").read_text(encoding="utf-8")
    assert all("I001" not in p.text for p in doc.paragraphs)
    assert all("I001" not in cell.text for t in doc.tables for row in t.rows for cell in row.cells)
    assert list(b["原版明确回执"].values)[1:]==[("2026-01","EAST",0,1,0,1)]
    assert list(b["当次回执"].values)[1:]==[("2026-01","EAST",1,1,0,2),("2026-02","WEST",1,1,1,2)]
    classification={r[:3]:r[3:] for r in list(b["同名分类独立底表"].values)[1:]}
    assert classification["2026-01","EAST","Pump"][:2]==("东站泵组（新名）",2)
    assert classification["2026-01","WEST","Pump"][:2]==("西站泵组",2)
    assert classification["2026-01","WEST","Meter"][:3]==("只在字典中的仪表",None,"未观察到该键")
    assert classification["2026-01","WEST","Fan"][:3]==(None,1,"未维护字典")
    reviewed={r[:3]:r[3:] for r in list(b["人工说明与事实"].values)[1:]}
    note=reviewed["2026-01","WEST","Pump"]
    assert note[:4]==("人工保留：下一轮现场复核",1,"已锁定内容待重新核对","锁定人工说明，不生成")
    assert note[4]!=original_basis


def client_in(tmp_path, monkeypatch):
    api=__import__("terminator.api.app",fromlist=["create_app"])
    monkeypatch.setattr(api,"PROFILES_DIR",tmp_path/"profiles")
    monkeypatch.setattr(api,"REPO_ROOT",tmp_path)
    monkeypatch.setattr(api,"_jobs",{})
    return TestClient(api.create_app())


def upload_batch(client,api,path):
    response=client.post(api+"/import",files={"file":(path.name,path.read_bytes())})
    assert response.is_success,response.text
    return response.json()


def metric_trial(client,profile,metric):
    r=client.post("/api/metrics/preview",json={"profile":profile,"metric":metric})
    assert r.is_success and not r.json()["mock"],r.text
    return r.json()["data"]


def import_zip(client, bundle):
    data = {"name":bundle.stem}
    sent = {"files":(bundle.name,bundle.read_bytes())}
    response = client.post("/api/profile-import/check",files=sent,data=data)
    assert response.is_success,response.text
    review = response.json()
    assert not [f for f in review["findings"] if f["level"]=="error"],review
    receipt = client.post("/api/profile-import/commit",files=sent,data={**data,"checked_name":review["name"],
                          "digest":review["digest"],"reviewed_source":"true"})
    assert receipt.status_code==201,receipt.text


def publish_material(client, path, *, mode, fields, version, title, source=None):
    selection = {"mode":mode,"title":title,"expected":version-1,
                 "mapping":{field:field for field in fields},
                 "confirmed":True,"complete_receipts":mode=="feedback"}
    if source:
        selection["source"]=source
    payload={"selection":json.dumps(selection)}
    sent={"file":(path.name,path.read_bytes())}
    route=BASE+"/auxiliary-evidence/version"
    check=client.post(route,files=sent,data=payload)
    assert check.is_success,check.text
    result=client.post(route,files=sent,data={**payload,"token":check.json()["review"]["token"]})
    assert result.is_success,result.text
    receipt=result.json()["saved"]
    assert receipt["version"]==version and (not source or receipt["id"]==source)
    return receipt["id"]


def bind_materials(client, target, feedback, dictionary, manual):
    active=read_profile(str(target))["render"]["ledgers"]
    feedback_columns = (("period","业务期"),("region","站点"),("feedback_count","有反馈"),
                        ("receipts","明确回执"),("pending","待回复"),("source_version","资料版本"))
    classification_columns = (("period","业务期"),("parent","站点"),("child","设备分类"),
                              ("definition","字典定义"),("fact_value","当期实际量"),
                              ("evidence_state","证据状态"),("source_version","字典版本"))
    review_columns = (("period","业务期"),("kind","站点"),("ref","设备分类"),("cause","人工说明"),
                      ("fact_value","当前事实量"),("evidence_state","证据状态"),
                      ("model_state","模型状态"),("fact_basis","当次核对依据"))
    for (metric,title,mode,source,params,inputs,rows,columns) in (
        ("feedback_fixed","原版明确回执","feedback",feedback,{"evidence_version":1},{},
         "receipt_rows",feedback_columns),
        ("feedback_current","当次回执","feedback",feedback,{},{},
         "receipt_rows",feedback_columns),
        ("inspection_classification","同名分类独立底表","classification",dictionary,
         {"evidence_fact_rows":"items","evidence_fact_period":"period","evidence_fact_parent":"site",
          "evidence_fact_child":"device_type","evidence_fact_value":"record_count"},
         {"facts":"inspection_volume"},"rows",classification_columns),
        ("inspection_manual_review","人工说明与事实","review",manual,
         {"evidence_fact_rows":"items","evidence_fact_period":"period","evidence_fact_kind":"site",
          "evidence_fact_ref":"device_type","evidence_fact_value":"review_count"},
         {"facts":"inspection_review_facts"},"rows",review_columns),
    ):
        saved=client.post(BASE+"/metrics",json={"id":metric,"module":"auxiliary_evidence",
                 "params":{"evidence_mode":mode,"evidence_source":source,**params},"inputs":inputs})
        assert saved.status_code==201,saved.text
        active[metric]={"metric":metric,"sheets":[{"sheet_name":title,"rows":rows,"limit_unbounded":True,
                   "columns":[{"key":field,"label":label} for field,label in columns]}]}
    saved=client.put(BASE+"/ledgers",json={"ledgers":active,"replace":True})
    assert saved.is_success,saved.text


def test_library_fixture_uses_different_key_and_workbook_shape(tmp_path,monkeypatch):
    path=tmp_path/"library"
    recipe().generate_library(path)
    with client_in(tmp_path,monkeypatch) as client:
        verify_library(client,path,tmp_path/"profiles")


def verify_library(client,path,root):
    import_zip(client,path/"synthetic_library.zip")
    library="/api/profiles/synthetic_library"
    for csv_name in ("initial.csv","append.csv"):
        upload_batch(client,library,path/csv_name)
    config=read_profile(str(root/"synthetic_library"))["render"]["ledgers"]
    config["loans"]["sheets"][0]["sheet_name"]="借阅复核"
    result=client.put(library+"/ledgers",json={"ledgers":config,"replace":True})
    assert result.is_success,result.text
    reopen=client.get(library+"/ledgers").raise_for_status().json()
    assert reopen["ledgers"][0]["sheets"][0]["sheetName"]=="借阅复核"
    b,doc=read_sheets(client,"synthetic_library")
    expected=json.loads((path/"expected.json").read_text())["appended"]
    assert list(b["借阅复核"].values)[1:]==[tuple(row) for row in expected]
    actual=[[cell.text for cell in row.cells] for row in doc.tables[0].rows][1:]
    assert actual==[[str(value) for value in row] for row in expected]


DETAIL_COLS = ("inspection_id","site","device_type","period","reading_c")


def detail_grant(client, profile):
    current=read_profile(str(profile))["data"]
    # Main application preview exercises the normal non-delivery path.
    for stage in (False, True):
        if stage:
            grant={k:current[k] for k in ("date_field","month_field","timezone")}
            grant.update(dataset=current["dataset_id"],fields={k:k for k in DETAIL_COLS})
            directory=profile.parent.parent/"data"
            directory.mkdir(exist_ok=True)
            (directory/"table_access.json").write_text(
                json.dumps({profile.name:{"inspection_authorized_details":grant}}),encoding="utf-8")
        p=client.post("/api/metrics/preview",json={"profile":profile.name,"metric":{
            "module":"source_detail","id":"inspection_authorized_details","detail_fields":list(DETAIL_COLS)}})
        assert p.is_success and not p.json()["mock"],p.text
        assert "preview_only" in p.text and "I001" not in p.text


def verify_original_and_similar(book, src, *, appended):
    rows = src.INITIAL + (src.APPEND if appended else ())
    expected = Counter(tuple(row[src.FIELDS.index(f)] for f in DETAIL_COLS) for row in rows)
    actual=Counter()
    pages=[sheet for sheet in book.worksheets if sheet.title.startswith("已授权原始读数")]
    assert len(pages)==(3 if appended else 2)
    for page in pages:
        header,*physical = list(page.values)
        assert header == ("巡检号","站点","设备类型","业务期","原始读数")
        assert 0<len(physical)<=4
        actual.update(physical)
    assert actual==expected
    assert list(book["明细权限和范围"].values)[1][:3]==("complete",len(rows),len(rows))
    readings=[r[-1] for r in actual.elements() if r[-1] is not None]
    summary=list(book["全期读数独立口径"].values)[1]
    assert summary[:2]==(len(readings),sum(readings))
    assert summary[2]==round(sum(readings)/len(readings),2)
    grouped={r[:3]:r[3:] for r in list(book["全期相似候选汇总"].values)[1:]}
    assert grouped["EAST","Pump",None][:5]==("combined",1,2,1,1)
    assert grouped["EAST","Pump",None][-1]==approx(.6875)
    assert grouped["WEST","Fan",None]==("combined",0,0,0,0,None)
    if appended:
        assert grouped["WEST","Pump",None][:5]==("combined",1,2,1,1)
        assert grouped["WEST","Pump",None][-1]==approx(7/12)
        monthly={r[:3]:r[3:] for r in list(book["逐期相似候选汇总"].values)[1:]}
        assert monthly["WEST","Pump","2026-02"]==("per_month",0,0,0,0,None)
        assert monthly["EAST","Pump","2026-02"][:5]==("per_month",1,2,1,1)
    assert list(book["相似预算与展示"].values)[1][:5]==(
        ("ok",10,6,2,1) if appended else ("ok",6,5,1,0))


def verify_exact_groups(book,src,*,appended):
    rows=src.INITIAL + (src.APPEND if appended else ())
    for monthly,title in ((False,"全期原文精确统计"),(True,"逐期原文精确统计")):
        records=Counter(
            (r[2],r[4],r[-1],r[6] if monthly else None) for r in rows if r[-1])
        repeats=[n for n in records.values() if n>=2]
        n=sum(records.values())
        groups,involved,leftover=len(repeats),sum(repeats),sum(k-1 for k in repeats)
        assert list(book[title].values)[1]==(
            len(rows),n,len(rows)-n,groups,involved,leftover,min(1,groups),max(0,groups-1))
    anonymous=list(book["匿名精确组样例"].values)[1:]
    if appended:
        [(key, involved, excess, months)]=anonymous
        assert isinstance(key,str) and key and (involved,excess,months)==(2,1,2)
    else:
        assert not anonymous
    assert ("blank_content",sum(not r[-1] for r in rows)) in list(book["原文精确分组排除"].values)
    by_month={r[1]:r[2:] for r in list(book["逐期原文分层"].values)[1:]}
    assert by_month==({"2026-01":(6,5,1,0,0,0),"2026-02":(4,3,1,0,0,0)}
                     if appended else {"2026-01":(6,5,1,0,0,0)})
