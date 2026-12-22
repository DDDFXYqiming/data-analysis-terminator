from __future__ import annotations

import json
import re
from collections import Counter
from copy import deepcopy

import pytest
from docx import Document

from scripts.seed_word_charts_888 import FACET, BAR, parts, seed
from terminator.render.chart_marks import facet_decoration
from terminator.render.long_series import align
from terminator.render.matrix_chart import view, word_plan, word_panels


def config(chapter="s1"):
    return parts()["render"]["content_templates"]["sections"][chapter]["blocks"]


def matrix_values(n=24):
    return {"items":[dict(device=f"Device {i:02}", state=status, n=value)
                     for i in range(1,n+1) for status,value in (("Good",0),("Review",i),("Closed",i),("Open",i))
                     if not (i == 3 and status == "Open")]}


def test_word_plan_sizes_by_usable_page_without_changing_values_or_order():
    block = config()[3]
    normalized = view(matrix_values(), block)
    raw = view(matrix_values(), {**block,"chart_options":{}})
    assert raw.values[0][raw.cols.index("Good")] == 0
    assert raw.values[2][raw.cols.index("Open")] is None
    assert normalized.values[2] == [None]*4 and normalized.bounds==(0,100)
    assert len(word_panels(normalized,16))==2
    portrait=word_plan(normalized,{"word_matrix_mode":"fit"},16,21.8)
    landscape=word_plan(normalized,{"word_matrix_mode":"fit"},24.7,13.0)
    assert len(portrait.panels)==1 and len(landscape.panels)>1 and "单幅" in landscape.note
    pairs=[(r,c) for rs,re,cs,ce in landscape.panels for r in range(rs,re) for c in range(cs,ce)]
    assert Counter(pairs)==Counter((r,c) for r in range(24) for c in range(4))
    assert all(landscape.image(p)[1] <= 13 for p in landscape.panels)
    long=deepcopy(matrix_values())
    for row in long["items"]:
        row["device"] += "需要在Word保留足够字号和完整行轴顺序"
    manual=word_plan(view(long,block),{"word_matrix_mode":"manual","word_matrix_rows":7,"word_matrix_cols":4},16,19)
    assert len(manual.panels)>=4 and all(p[1]-p[0] <= 7 for p in manual.panels)
    refused=word_plan(normalized,{"word_matrix_mode":"fit"},5,22)
    assert not refused.panels and "字号" in refused.note


def test_facet_selection_uses_joint_keys_and_marks_only_provable_change():
    block=config("s2")[0]
    records=[dict(site=group,period=f"2026-0{i}",n=n,change_pct=change)
             for group,values,changes in [
                 ("North",[20,24,29,21],[None,20,21,-28]),("South",[0,7,5,10],[None,999,-30,100]),
                 ("West",[5,10,11,12],[None,100,10,10])]
             for i,(n,change) in enumerate(zip(values,changes,strict=True),1)]
    def compute(rows, given=block):
        labels, result, problem=align(rows,"period","site","n",True)
        assert not problem
        return facet_decoration(given,rows,"items","period","n","site",labels,result)
    expected=[("North","2026-02",24,20),("South","2026-02",7,None),("West","2026-03",11,10)]
    appended=[*reversed(records),dict(site="North",period="2026-05",n=30,change_pct=43)]
    for rows in (records,appended):
        assert [(x["series"],x["label"],x["value"],x["change"]) for x in compute(rows)]==expected
    changed = [r for r in records if not (r["site"]=="West" and r["period"]=="2026-03")]
    assert [x["series"] for x in compute(changed)]==["North","South"]
    duplicated=[*records,dict(site="North",period="2026-02",n=1,change_pct=21)]
    assert (compute(duplicated)[0]["value"],compute(duplicated)[0]["change"])==(25,None)


def test_formal_docx_html_and_real_pdf_layout(tmp_path,monkeypatch):
    import importlib
    import os
    import shutil
    import subprocess
    import time
    from urllib.parse import quote

    if os.getenv("DAT_VERIFY_WORD_888") != "1":
        pytest.skip("optional real local DOCX, HTML and LibreOffice/Poppler pagination")
    from fastapi.testclient import TestClient
    from terminator.api.profiles_io import write_profile
    from terminator.config.profile import load_profile
    from terminator.config.settings import get_settings
    from terminator.data import dataset

    soffice, pdftotext, pdfimages = (shutil.which(x) for x in ("soffice","pdftotext","pdfimages"))
    assert soffice and pdftotext and pdfimages
    root=tmp_path/"qa"
    root.mkdir()
    seed(root)
    app=importlib.import_module("terminator.api.app")
    monkeypatch.setattr(app,"PROFILES_DIR",root/"profiles")
    monkeypatch.setattr(app,"REPO_ROOT",root)
    monkeypatch.setattr(app,"_jobs",{})
    monkeypatch.setenv("ENABLE_SCHEDULE","false")
    monkeypatch.setenv("LLM_BASE_URL","")
    monkeypatch.setenv("LLM_API_KEY","")
    monkeypatch.setenv("LLM_MODEL","")
    get_settings.cache_clear()

    def run(client,key,orientation,legacy):
        profile=root/"profiles"/key
        if legacy:
            profile.mkdir(parents=True)
            setting=parts(orientation,legacy=True)
            setting["data"]["dataset_id"]=dataset.new_id()
            write_profile(profile,setting)
        else:
            archive=root/f"word-charts-{orientation}.zip"
            files=[("files",(archive.name,archive.read_bytes(),"application/zip"))]
            check=client.post("/api/profile-import/check",data={"name":key},files=files)
            assert check.status_code==200,check.text
            checked=check.json()
            receipt=client.post("/api/profile-import/commit",data={"name":key,"checked_name":checked["name"],
                                "digest":checked["digest"],"reviewed_source":"true"},files=files)
            assert receipt.status_code==201,receipt.text
            assert receipt.json()["name"]==key
            setting=load_profile(str(profile))
        dataset.import_local(profile,setting["data"],root/"charts.csv",replace=False,expected=0)
        request=client.get("/api/reports/preview",params={"profile":key})
        assert request.status_code==200,request.text
        preview=request.json()
        b=preview["chapters"][0]["sections"][0]["blocks"]
        expected=[item["data"]["_wordMatrixLayout"]["count"] for item in b if (item.get("data") or {}).get("_wordMatrixLayout")]
        res=client.post("/api/reports/run",json={"profile":key}).raise_for_status().json()
        job=res["jobId"]
        for _ in range(300):
            out=client.get(f"/api/reports/jobs/{job}").raise_for_status().json()
            if out["status"] not in ("running","queued"):
                break
            time.sleep(.15)
        assert out["status"]=="done",out
        files={}
        for entry in out["outputs"]:
            name=entry["name"]
            if name.endswith((".docx",".html")):
                response=client.get(f"/api/reports/jobs/{job}/files/{quote(name,safe='')}")
                assert response.status_code==200,response.text[:200]
                path=root/f"{key}{name[name.rfind('.'):]}"
                path.write_bytes(response.content)
                files[path.suffix]=path
        assert set(files)=={".docx",".html"}
        doc=Document(files[".docx"])
        assert (doc.sections[0].page_width>doc.sections[0].page_height)==(orientation=="landscape")
        paragraphs=[p.text for p in doc.paragraphs]
        assert sum("Matrix 24" in p and "图" in p and p.startswith("图") for p in paragraphs)==1
        assert any("See 图 1-3" in p for p in paragraphs)
        if expected:
            assert len(doc.inline_shapes)==sum(expected)+2,(len(doc.inline_shapes),expected)
            assert sum(p.startswith("续图 ") for p in paragraphs)==sum(n-1 for n in expected)
        layout=root/key
        layout.mkdir()
        process=subprocess.run([soffice,f"-env:UserInstallation={layout.as_uri()}","--headless","--convert-to","pdf",
                                "--outdir",str(root),str(files[".docx"])],capture_output=True,text=True,timeout=75,check=True)
        pdf=root/f"{key}.pdf"
        assert pdf.is_file(),process.stdout+process.stderr
        pages=subprocess.check_output([pdftotext,"-layout",str(pdf),"-"],text=True).split("\f")
        pages=[p for p in pages if p.strip()]
        info=subprocess.check_output([pdfimages,"-list",str(pdf)],text=True)
        image_pages=Counter(int(row.split()[0]) for row in info.splitlines()[2:] if row.split()[2]=="image")
        assert sum(image_pages.values())==len(doc.inline_shapes),(image_pages,len(doc.inline_shapes))
        page_map={}
        def page(marker):
            found=[i for i,p in enumerate(pages,1) if re.sub(r"\s+","",marker) in re.sub(r"\s+","",p)]
            assert len(found)==1,(marker,found)
            return found[0]
        if legacy:
            page_map[BAR]=page("图 1-6 Tall devices")
            page_map["Tall devices lead"]=page("Lead for tall devices")
            assert page_map[BAR]!=page_map["Tall devices lead"]
        else:
            for title,lead,note in ((FACET,"Lead for facet station chart","Note for facet station chart"),
                                    (BAR,"Lead for tall devices","Note for tall devices")):
                where=page(title)
                assert where==page(lead)==page(note) and image_pages[where]>=1,(title,where,page(lead),page(note))
                page_map[title]=where
            for p in paragraphs:
                if p.startswith("续图 "):
                    candidates=[i for i,content in enumerate(pages,1) if re.sub(r"\s+","",p) in re.sub(r"\s+","",content)]
                    assert candidates and all(image_pages[i] for i in candidates),(p,candidates)
            html=files[".html"].read_text(encoding="utf-8")
            for line in ("North / 2026-02：24；变化率 20%", "South / 2026-02：7；变化率 —",
                         "West / 2026-03：11；变化率 10%"):
                assert line in html,line
                assert any(line in p for p in paragraphs),line
            assert "999%" not in html and "999%" not in "\n".join(paragraphs)
        return {"job":job,"images":len(doc.inline_shapes),"preview":expected,"pages":len(pages),
                "group_pages":page_map,"image_pages":dict(image_pages)}

    try:
        with TestClient(app.create_app()) as client:
            old=run(client,"legacy_888","portrait",True)
            portrait=run(client,"portrait_888","portrait",False)
            landscape=run(client,"landscape_888","landscape",False)
    finally:
        get_settings.cache_clear()
    assert portrait["preview"][:3]==[1,1,1]
    assert landscape["preview"][:3]==[2,2,2]
    assert old["images"]!=portrait["images"] or old["pages"]!=portrait["pages"]
    print("Formal downloaded layout",json.dumps({"old":old,"portrait":portrait,"landscape":landscape},ensure_ascii=False))
