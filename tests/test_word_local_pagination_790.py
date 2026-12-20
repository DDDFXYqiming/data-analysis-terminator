from __future__ import annotations

from collections import Counter
from copy import deepcopy
import csv
from pathlib import Path
import re
import shutil
import subprocess

import pytest
from docx import Document
from docx.oxml.ns import qn

from terminator.api.profiles_io import write_profile
from terminator.render.blocks import Paragraph, Table, markdown_to_blocks
from terminator.render.docx_report import render_all_docx
from terminator.render.word_pagination import Controls, Point, validate_pagination

PROFILE = "word_layout_sample"
TITLE = "Word 局部分页（合成样例）"
SECTION = "版式复核"
BODY = "BODY-TARGET"
BODY_NEXT = "BODY-NEXT"
TABLE = "TABLE-TARGET"
NOTE = "NOTE-TARGET"
NOTE_NEXT = "NOTE-NEXT"
FIGURE = "FIGURE-TARGET"
FIGURE_NOTE = "FIGURE-NOTE"
FILE = "word_local"
LONG_TEXT = "OVER-TOP " + " ".join(
    f"LINE-{i:03} 以下是可跨页的独立长行资料，必须完整保留。"
    for i in range(1, 125)
) + " OVER-END"
FAKE = "\ue070DATW_" + "0"*24 + "_2\ue071"
FIELDS = ("code", "detail")


def profiles():
    layout = [{"type": "text", "text": f"BEFORE-MASTER\n{FAKE}\n" + "\n".join(f"BEFORE-{i:02} 合成正文边界样本" for i in range(15))},
              {"type": "text", "text": BODY+" 此段单独设置分页。"},
              {"type": "text", "text": BODY_NEXT+" 此段不修改设置。"},
              {"type": "table", "title": TABLE, "metric": "detail", "rows": "items", "limit_unbounded": True,
               "repeat_headers": True, "columns": [{"key":"code","label":"线索","width":2.5},
                  {"key":"detail","label":"合成说明","width":10}], "note": NOTE+" 本表保留原证据。"},
              {"type": "text", "text": NOTE_NEXT+" 与上条注释同页，随后为图。"},
              {"type": "chart", "title": FIGURE, "metric": "summary", "chart_type":"bar",
               "rows":"items","label":"code","value":"count","note":"FIGURE-NOTE 图来源说明。"},
              {"type": "text", "text": "REPORT-END 结束。"}]
    return {
        "data": {"engine":"duckdb","adapter":"field_pool","dataset_id":"ds_"+"79"*16,
                 "required_fields":list(FIELDS),"field_types":dict.fromkeys(FIELDS,"keyword"),"identity_fields":["code"]},
        "metrics": {"metrics": [
            {"id":"detail","module":"aggregate","dimensions":[{"key":k,"field":k} for k in FIELDS],
             "measures":[{"key":"count","op":"count"}],"sort":[{"key":"code","order":"asc"}]},
            {"id":"summary","module":"aggregate","dimensions":[{"key":"code","field":"code"}],
             "measures":[{"key":"count","op":"count"}],"sort":[{"key":"code","order":"asc"}]},
        ]},
        "report": {"title":TITLE,"heading_titles":"plain-v2","chapters":[{"id":"c","title":"出版对照","sections":[
                    {"id":"s","title":SECTION,"renderer":"table_section","metrics":["detail","summary"]}]}],
                   "outputs":{fmt:[{"key":fmt,"filename":f"{FILE}.{extension}"}]
                              for fmt,extension in (("docx","docx"),("html","html"),("markdown","md"))}},
        "render": {"docx":{"preset":"formal","numbering":{"enabled":True},
                   "page":{"size":"A4","margin_cm":[2,2,2,2]},
                   "fonts":{"body":{"asiatype":"Noto Serif CJK SC","latin":"Liberation Serif","size":14,"line_spacing_pt":23}},
                   "table":{"font_size":12,"line_spacing_pt":16,"repeat_header_row":True,"repeat_table_context":True}},
                   "content_templates":{"sections":{"s":{"blocks":layout}}}},
    }


def set_local(config):
    blocks = config["render"]["content_templates"]["sections"]["s"]["blocks"]
    blocks[1]["word_pagination"] = {"body":{"page_before":True,"keep_next":True}}
    blocks[3]["word_pagination"] = {"caption":{"page_before":True},"note":{"page_before":True,"keep_next":True},
                                    "data_rows":"keep_short"}
    blocks[5]["word_pagination"] = {"caption":{"page_before":True},"note":{"keep_lines":True}}


def sample_rows():
    return [("A-SHORT","短行一"),("B-LONG",LONG_TEXT),("C-SHORT","短行二")]


def write_rows(path: Path):
    with path.open("x",newline="",encoding="utf-8-sig") as fh:
        writer=csv.writer(fh)
        writer.writerow(FIELDS)
        writer.writerows(sample_rows())


def generate(path: Path, mode, adjust=None):
    config = profiles()
    if mode=="local":
        set_local(config)
    if adjust:
        adjust(config)
    path.mkdir()
    profile=path/"fixture"
    profile.mkdir()
    write_profile(profile,config)
    metrics = {"detail":{"items":[dict(code=k,detail=v,count=1) for k,v in sample_rows()]},
               "summary":{"items":[dict(code=k,count=1,sample_n=n) for n,(k,_) in enumerate(sample_rows(),1)]}}
    return render_all_docx({"raw":{"c":metrics},"metric_results":metrics},{},path,str(profile))["docx"]


def page_contents(path, output):
    soffice, pdftotext = shutil.which("soffice"), shutil.which("pdftotext")
    if not soffice or not pdftotext:
        pytest.skip("LibreOffice and Poppler required for real layout proof")
    command = [soffice, "-env:UserInstallation="+(output/"lo").as_uri(), "--headless",
               "--convert-to", "pdf", "--outdir", str(output), str(path)]
    result = subprocess.run(command,capture_output=True,text=True,check=True,timeout=50)
    pdf=output/(path.stem+".pdf")
    assert pdf.is_file(),result.stdout+result.stderr
    pages = subprocess.run([pdftotext,"-layout",str(pdf),"-"],capture_output=True,text=True,check=True).stdout.split("\f")
    return pages[:-1] if not pages[-1].strip() else pages


def page_of(pages, marker):
    return [n for n,p in enumerate(pages,1) if marker in p]


def verify_layout(docx, mode, artifact_dir):
    doc = Document(docx)
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "DATW_" not in all_text
    pars = {k: next(p for p in doc.paragraphs if k in p.text)
            for k in (BODY,BODY_NEXT,NOTE,NOTE_NEXT,FIGURE,FIGURE_NOTE)}
    assert len(doc.inline_shapes)==1
    table = doc.tables[0]
    assert all(table.rows[i]._tr.xpath("./w:trPr/w:tblHeader") for i in (0,1))
    assert LONG_TEXT == table.rows[3].cells[1].text
    row_flags = [row._tr.xpath("./w:trPr/w:cantSplit") for row in table.rows[2:]]
    assert all(len(flags) == 1 for flags in row_flags)
    flags = [props[0].get(qn("w:val")) for props in row_flags]
    assert flags == (["true","false","true"] if mode=="local" else ["false"]*3)
    assert bool(pars[BODY].paragraph_format.page_break_before) == (mode=="local")
    assert bool(pars[BODY].paragraph_format.keep_with_next) == (mode=="local")
    assert not pars[BODY_NEXT].paragraph_format.keep_with_next
    assert bool(pars[NOTE].paragraph_format.page_break_before) == (mode=="local")
    assert bool(pars[NOTE].paragraph_format.keep_with_next) == (mode=="local")
    assert bool(pars[FIGURE].paragraph_format.page_break_before) == (mode=="local")
    assert pars[FIGURE].paragraph_format.keep_with_next
    assert bool(pars[FIGURE_NOTE].paragraph_format.keep_together) == (mode=="local")
    pages = page_contents(docx,artifact_dir)
    assert page_of(pages,"OVER-TOP") and page_of(pages,"OVER-END")
    assert page_of(pages,"OVER-TOP")[0] < page_of(pages,"OVER-END")[0]
    assert Counter(re.findall(r"LINE-\d{3}","".join(pages))) == Counter(f"LINE-{i:03}" for i in range(1,125))
    assert page_of(pages,BODY) == page_of(pages,BODY_NEXT)
    first_table=page_of(pages,TABLE)[0]
    assert page_of(pages,"A-SHORT") == [first_table]
    if mode=="local":
        assert page_of(pages,"BEFORE-MASTER")[0] < page_of(pages,BODY)[0] < first_table
        assert page_of(pages,NOTE)==page_of(pages,NOTE_NEXT)
        assert page_of(pages,"C-SHORT")[0] < page_of(pages,NOTE)[0] < page_of(pages,FIGURE)[0]
    for i,page in enumerate(pages,1):
        assert re.sub(r"[\s\d]+","",page), f"spurious empty page {i}"
    if exe:=shutil.which("pdfimages"):
        pdf=artifact_dir/(docx.stem+".pdf")
        listing=subprocess.run([exe,"-list",str(pdf)],capture_output=True,text=True,check=True).stdout
        images=[int(line.split()[0]) for line in listing.splitlines()[2:] if line.split()]
        assert page_of(pages,FIGURE)[0] in images
    return pages


def test_only_word_local_and_restore_actual_layout(tmp_path):
    docs = {mode: generate(tmp_path/mode,mode) for mode in ("default","local","restored")}
    pages = {mode:verify_layout(path,mode,path.parent) for mode,path in docs.items()}
    assert pages["default"]==pages["restored"]
    assert page_of(pages["default"],BODY) == page_of(pages["default"],"BEFORE-MASTER")
    print({mode:{key:page_of(p,key) for key in (BODY,BODY_NEXT,TABLE,NOTE,NOTE_NEXT,FIGURE,"OVER-TOP","OVER-END")}
           for mode,p in pages.items()})


def test_markers_single_use_no_effect_on_later_blocks_and_no_foreign_token():
    c=Controls()
    lines=[]
    c.add(lines,"paragraph",Point(page_before=True))
    content = "\n".join([lines[0],FAKE,"ACTUAL",lines[0],"LATER "+FAKE])
    parsed = markdown_to_blocks(content,word_controls=c)
    assert [x.text.strip() for x in parsed] == ["ACTUAL","LATER"]
    assert all(isinstance(x,Paragraph) for x in parsed)
    assert parsed[0].word_placement.point.page_before is True
    assert parsed[1].word_placement is None
    cfg=profiles()["render"]
    limited=deepcopy(cfg["content_templates"]["sections"]["s"]["blocks"][1])
    limited["word_pagination"]={"body":{"page_before":True}}
    cfg["content_templates"]["sections"]["s"]["blocks"] = [{"type":"row","blocks":[limited,deepcopy(limited)]}]
    with pytest.raises(ValueError,match="并排组"):
        validate_pagination(cfg)


def test_word_chart_pagination_uses_actual_caption_and_special_chart_keeps_its_analysis(tmp_path):
    def unnumbered(cfg):
        cfg["render"]["docx"]["numbering"]["enabled"] = False
        chart = cfg["render"]["content_templates"]["sections"]["s"]["blocks"][5]
        chart["word_pagination"]["caption"].update(keep_next=False, keep_lines=True)

    lower_dir = tmp_path/"lower"
    lower = generate(lower_dir,"local",unnumbered)
    doc = Document(lower)
    title = next(p for p in doc.paragraphs if FIGURE in p.text)
    pic = next(p for p in doc.paragraphs if p._p.xpath(".//w:drawing"))
    assert pic.paragraph_format.page_break_before is True
    assert pic.paragraph_format.keep_with_next is True
    assert title.paragraph_format.keep_with_next is False
    assert title.paragraph_format.keep_together is True
    pages = page_contents(lower,lower_dir)
    assert page_of(pages,NOTE)[0] < page_of(pages,FIGURE)[0]
    if exe:=shutil.which("pdfimages"):
        rows = subprocess.run([exe,"-list",str(lower.with_suffix(".pdf"))],capture_output=True,text=True,
                              check=True).stdout.splitlines()[2:]
        assert [int(row.split()[0]) for row in rows if row.split()[2] == "image"] == page_of(pages,FIGURE)

    def scatter(cfg):
        chart = cfg["render"]["content_templates"]["sections"]["s"]["blocks"][5]
        chart.update(chart_type="scatter",scatter_x="count",scatter_y="sample_n",scatter_id="code")
        chart["word_pagination"]["note"] = {"page_before":True}

    special_dir = tmp_path/"scatter"
    special = generate(special_dir,"local",scatter)
    doc = Document(special)
    assert len(doc.inline_shapes) == 1
    assert all(not p.paragraph_format.page_break_before for p in doc.paragraphs if FIGURE in p.text)
    analysis = next(p for p in doc.paragraphs if "有效配对 3 行" in p.text)
    assert not analysis.paragraph_format.page_break_before
    note = next(p for p in doc.paragraphs if FIGURE_NOTE in p.text)
    assert note.paragraph_format.page_break_before is True
    pages = page_contents(special,special_dir)
    assert page_of(pages,"有效配对 3 行")[0] < page_of(pages,FIGURE_NOTE)[0]


def test_empty_table_cannot_assign_its_note_pagination_to_the_previous_table():
    controls = Controls()
    lines = ["| A |", "| --- |", "| prior |", ""]
    owner = object()
    controls.add(lines,"table",table_owner=owner)
    lines.append("")  # an empty, untitled table with suppressed empty text
    controls.add(lines,"note",Point(page_before=True),table_owner=owner)
    lines.append("<small>独立空表提示</small>")
    earlier, note = markdown_to_blocks("\n".join(lines),word_controls=controls)
    assert isinstance(earlier,Table) and earlier.word_note is None
    assert isinstance(note,Paragraph) and note.word_placement.point.page_before is True
