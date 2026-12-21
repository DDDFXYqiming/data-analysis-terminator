from __future__ import annotations

from collections import Counter
from importlib import import_module
from io import BytesIO
from pathlib import Path
import re
import subprocess
from time import monotonic, sleep
from urllib.parse import quote

from docx import Document
from fastapi.testclient import TestClient
from lxml import html
from openpyxl import load_workbook
import pytest

from scripts.seed_join_rank_sample_858 import FRONT, GAP, KEY, LONG, METRIC, SHEET, TAIL, VALUE, join, seed, write_rows
from terminator.analysis.metrics.standalone.result_key_join import align, check_binding, parse
from terminator.config.profile import read_profile
from terminator.data import dataset
from terminator.render.table_rank_window import select_rank_window


def configured(start=1, stop=2, ties="position", **options):
    return {"metric":METRIC,"rows":"rows","limit":1,"table_order":{"key":VALUE,"direction":"desc"},
            "table_rank_window":{"start":start,"stop":stop,"ties":ties,"identity":KEY},**options}


def sources():
    return {role:{"complete":True,"items":[dict(code=f"A{i:02}",n=n)
            for i,n in zip(order,values,strict=True)]} for role,order,values in (
            ("left",[1,2,3,4,5,6],[100,90,70,60,50,40]),("right",[3,5,2,1,4],[8,0,8,12,2]))}


def ids(result, block):
    return [r[KEY] for r in select_rank_window(result,block).rows]


def product(src=None):
    return align(parse(join(METRIC,"visits","talks")), src if src is not None else sources())


def test_sort_ties_on_the_exact_join_and_filter_before_rank():
    result=product()
    assert ids(result,configured())==["A01","A02"]
    assert "边界有同分" in select_rank_window(result,configured()).note
    assert ids(result,configured(3,None))==["A03","A04","A05"]
    assert ids(result,configured(ties="competition"))==["A01","A02","A03"]
    assert ids(result,configured(3,None,"competition"))==["A04","A05"]
    assert "跳号空档" in select_rank_window(result,configured(3,3,"competition")).note
    assert "空白 1" in select_rank_window(result,configured(3,None)).note
    filtered=configured(row_filter={"key":"visits","op":"lt","value":100})
    assert ids(result,filtered)==["A02","A03"]
    assert [r[VALUE] for r in result["rows"]][-2:]==[0,None]
    src=sources()
    src["right"]["items"][0]["n"]=8.004
    for group in src.values():
        group["items"].reverse()
    assert round(8.004,2)==8 and ids(product(src),configured())==["A01","A03"]


@pytest.mark.parametrize("patch, phrase", [
    (lambda d:d["rows"].pop(), "完整关联证据"),
    (lambda d:d.pop("_join_view"), "完整关联证据"),
    (lambda d:d.update(approximate=True), "近似"),
    (lambda d:d.update(truncatedRowSets=["rows"]), "截断"),
    (lambda d:d.update(rowset_coverage={"rows":"unknown"}), "完整关联证据"),
    (lambda d:d["rows"][-1].update({KEY:"A01"}), "重复"),
    (lambda d:d["rows"][-1].update({KEY:""}), "为空"),
    (lambda d:d["joinCounts"].update(rightEmpty=1), "空身份键"),
    (lambda d:d["rows"][-1].pop(VALUE), "缺少已发布"),
    (lambda d:d.update(_join_view='{"keys":["parent","exhibit_code"],"measures":["talks"],"rowCount":6}'), "省略父键"),
    (lambda d:d.update(_join_view='{"keys":["exhibit_code"],"measures":["visits"],"rowCount":6}'), "公开"),
])
def test_join_guards_apply_to_entire_input_not_just_rows_that_survive_filter(patch,phrase):
    result=product()
    patch(result)
    selection=select_rank_window(result,configured(row_filter={"key":"visits","op":"gte","value":50}))
    assert not selection.rows and phrase in selection.note and f"{METRIC} / rows" in selection.note


def test_actual_join_refuses_two_untrusted_inputs_before_it_can_sign_rows():
    from scripts.seed_join_rank_sample_858 import aggregate
    cfg=join(METRIC,"visits","talks")
    definitions={k:aggregate(k,"small",role) for k,role in (("visits","left"),("talks","right"))}
    with pytest.raises(ValueError,match="公开"):
        check_binding({**cfg,"join_right_columns":["label=talks"]},definitions)
    src=sources(); src["right"]["items"].append(src["right"]["items"][0])
    with pytest.raises(ValueError,match="键重复"):
        product(src)
    src=sources(); src["right"]["complete"]=False
    with pytest.raises(ValueError,match="部分"):
        product(src)


def test_save_reopen_joined_gallery_official_outputs(tmp_path,monkeypatch):
    profile=tmp_path/"profiles"/"gallery"
    assert seed(profile)["rowCount"]==103
    app=import_module("terminator.api.app")
    monkeypatch.setattr(app,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(app,"REPO_ROOT",tmp_path)
    base="/api/profiles/gallery"
    with TestClient(app.create_app()) as client:
        before=client.get(base).json()
        cfg=read_profile(str(profile))
        blocks=cfg["render"]["content_templates"]["sections"]["rank"]["blocks"]
        # Move the two table blocks, leaving text references bound by title.
        blocks[1],blocks[2]=blocks[2],blocks[1]
        saved=client.put(base,json={"parts":{"metrics":cfg["metrics"],"render":cfg["render"]},
                                    "expectedRevision":before["revision"]})
        assert saved.status_code == 200,saved.text
        reopened=client.get(base).json()
        rerender=reopened["parts"]["render"]["content_templates"]["sections"]["rank"]["blocks"]
        assert [b.get("title") for b in rerender[1:3]]==[TAIL,FRONT]
        assert [b["rows"] for b in rerender[1:]]==["rows"]*5

        metric=reopened["parts"]["metrics"]["metrics"][2]
        def preview():
            response=client.post("/api/metrics/preview",json={"profile":"gallery","metric":metric})
            assert response.status_code==200 and not response.json()["mock"],response.text
            return response.json()["data"]

        out=preview()
        assert out["rowset_coverage"]["rows"]=="complete"
        assert out["joinCounts"]==dict(matched=5,leftOnly=1,rightOnly=0,leftEmpty=0,rightEmpty=0)
        assert ids(out,rerender[2])==["A01","A02"]
        request=client.post("/api/reports/run",json={"profile":"gallery"})
        assert request.status_code==200,request.text
        job=request.json()["jobId"]
        until=monotonic()+55
        while True:
            response=client.get(f"/api/reports/jobs/{job}")
            assert response.status_code==200,response.text
            done=response.json()
            if done["status"] not in ("queued","running") or monotonic()>until:
                break
            sleep(.05)
        assert done["status"]=="done",done
        products={}
        download=tmp_path/"download"; download.mkdir()
        for record in done["outputs"]:
            name=record["name"]
            got=client.get(f"/api/reports/jobs/{job}/files/{quote(name)}")
            assert got.status_code==200,got.text[:200] if got.status_code!=200 else ""
            ext=Path(name).suffix
            products[ext]=got.content
            (download/f"gallery{ext}").write_bytes(got.content)
        assert set(products)=={".docx",".xlsx",".html",".md"}
        # Source changed once; preview saved ranking once more, no second formal job needed.
        extra=tmp_path/"update.csv"
        write_rows(extra,[("T2-A04","small","right","A04","皮带轮",13)])
        assert dataset.import_local(profile,cfg["data"],extra,replace=False,expected=1)["dataset"]["version"]==2
        assert client.get(base).status_code==200
        updated=preview()
        assert ids(updated,rerender[2])==["A04","A01"]

    doc=Document(BytesIO(products[".docx"]))
    paragraphs=[p.text for p in doc.paragraphs]
    assert any("文内核对 表 1-2 与 表 1-1" in p for p in paragraphs),paragraphs
    assert not any(f"1-5 {GAP}" in p for p in paragraphs)
    assert any("跳号空档" in p for p in paragraphs)
    rows=[[r.cells[0].text for r in t.rows[1:]] for t in doc.tables]
    expected=[["A03","A04","A05"],["A01","A02"],["A01","A02","A03"],["A04","A05"]]
    assert rows[:4]==expected and len(rows)==5,rows[:4]
    assert len(set(rows[0]+rows[1]))==5 and not set(rows[0])&set(rows[1])
    assert len(set(rows[2]+rows[3]))==5 and not set(rows[2])&set(rows[3])
    assert set(rows[4])=={f"LAY-{i:03} "+"陈列说明用于检查实际跨页表头和边界行。"*3+f" END-{i:03}" for i in range(1,47)}
    assert len(rows[4])==46 and doc.tables[-1].rows[0]._tr.xpath("./w:trPr/w:tblHeader")

    workbook=load_workbook(BytesIO(products[".xlsx"]),data_only=True)
    try:
        actual={r[0]:r[1:] for r in workbook[SHEET].values if r[0] in {"A01","A02","A03","A04","A05","A06"}}
    finally:
        workbook.close()
    assert actual==dict(A01=(100,12),A02=(90,8),A03=(70,8),A04=(60,2),A05=(50,0),A06=(40,None))
    assert sum(v[1] for v in actual.values() if v[1] is not None)==30
    tail=[r.cells[-2].text for r in doc.tables[0].rows[1:]]
    head=[r.cells[-1].text for r in doc.tables[1].rows[1:]]
    assert sum(map(int,head+tail))==30
    html_rows=[[r.xpath("./td")[0].text_content() for r in t.xpath(".//tr[td]")]
               for t in html.fromstring(products[".html"]).xpath("//table")]
    assert html_rows[:4]==expected
    md=products[".md"].decode()
    assert "文内核对 表 1-2 与 表 1-1" in md and "空白 1" in md
    assert "| A05 | 0 | 50 |" in md and "A06" not in md
    print(f"Formal job {job}: 5 matches/1 unmatched; position+competition sum=30; 6-row XLSX and 46-row Word table")


def rendered_pages(pdf):
    text=subprocess.check_output(["pdftotext","-layout",str(pdf),"-"],text=True)
    pages=[p for p in text.split("\f") if p.strip()]
    spans={}
    for name in ("LAY","END"):
        found=[(row,i) for i,p in enumerate(pages,1) for row in re.findall(rf"{name}-(\d{{3}})",p)]
        assert Counter(x[0] for x in found)==Counter(f"{i:03}" for i in range(1,47))
        spans[name]=dict(found)
    long_pages=sorted(set(spans["LAY"].values())|set(spans["END"].values()))
    assert len(long_pages)>1
    for i in long_pages:
        assert re.search(r"展\s*品\s*编\s*号",pages[i-1]),i
    assert LONG in pages[long_pages[0]-1]
    assert all(spans["LAY"][i]<=spans["END"][i] for i in spans["LAY"])
    return {"pages":len(pages),"ranking_pages":long_pages,"rows":46,
            "long_rows_continued":sum(spans["LAY"][i]!=spans["END"][i] for i in spans["LAY"])}


if __name__=="__main__":
    import sys
    print(rendered_pages(Path(sys.argv[1])))
