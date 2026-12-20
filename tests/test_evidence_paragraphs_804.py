from copy import deepcopy

import pytest
from docx import Document
from lxml import html

from terminator.api.profiles_io import write_profile
from terminator.config import load_profile, load_report_spec
from terminator.render.artifact_readback import prepare_artifacts, read_artifacts
from terminator.render.docx_report import render_all_docx
from terminator.render.evidence_paragraphs import evaluate, paragraph_copy, preview, render, validate
from terminator.render.html_report import render_all_html
from terminator.render.markdown import render_all_markdown
from terminator.render.prose_anchors import publishing


def config(**changes):
    return {"type":"evidence_paragraphs","metric":"m","rows":"items","title":"按地区逐项说明",
            "group_key":"cluster","object_keys":["code"],"rank_by":"quantity", "top":2,
            "paragraph_text":"对象 {row.code} 位列 {layout.rank}，值 {row.quantity:int}。",
            "zero_text":"对象 {row.code} 是真零 {row.quantity:int}，位列 {layout.rank}。",
            "lead_text":"本次列出了 {layout.shown} 个对象。",
            "tail_text":"当前可排名 {layout.ranked} 行，源总量为 {source.total:int}。",
            "missing_text":"历史来源未接入；不引用或补猜历史。",
            "empty_text":"源确有空行集。",
            "filtered_text":"筛选后没有对象。",
            **changes}


def data():
    return {"complete":True,"total":31,"items":[
        {"cluster":"南","code":"009","quantity":0},
        {"cluster":"北","code":"003","quantity":5},
        {"cluster":"北","code":"001","quantity":9},
        {"cluster":"北","code":"002","quantity":5},
        {"cluster":"北","code":"004","quantity":2},
    ]}


def text_rows(plan):
    return [paragraph_copy(p,"m")["text"] for p in plan.paragraphs]


def test_group_rank_ties_sort_by_stable_keys_and_true_zero_no_plan_merging():
    result=evaluate(config(),data())
    assert result.state=="ready" and not result.notes
    assert text_rows(result)==[
        "本次列出了 4 个对象。",
        "对象 001 位列 1，值 9。",
        "对象 002 位列 2，值 5。",
        "对象 003 位列 2，值 5。",
        "对象 009 是真零 0，位列 1。",
        "当前可排名 5 行，源总量为 31。",
    ]
    reverse={**data(),"items":list(reversed(data()["items"]))}
    assert text_rows(evaluate(config(),reverse))==text_rows(result)
    assert "003" not in "".join(text_rows(evaluate(config(include_ties=False),reverse)))


def test_unknowns_are_not_zeros_and_bad_objects_do_not_take_ranks():
    d=data()
    d["items"] += [{"cluster":"北","code":"900","quantity":70},{"cluster":"北","code":"900","quantity":"8"},
                   {"cluster":"北","code":"901","quantity":None},{"cluster":"北","quantity":100}]
    result=evaluate(config(),d)
    assert text_rows(result)==text_rows(evaluate(config(),data()))
    assert "重复" in result.notes[0] and "不是数值" in result.notes[0] and "源第 9 行" in result.notes[0]
    assert evaluate(config(when_missing="block"),d).block
    assert evaluate(config(selection={"key":"quantity","op":"gt","value":99}),data()).state=="filtered"
    assert evaluate(config(selection={"key":"absent","op":"gt","value":99}),data()).state=="unusable"
    assert evaluate(config(),{"items":[]}).state=="empty"
    assert evaluate(config(),{"rows":[]}).state=="missing"
    assert evaluate(config(),{"items":[],"complete":False}).state=="limited"
    assert evaluate(config(),{"items":[{"quantity":0}],"rowset_coverage":{"items":"limited"}}).state=="limited"
    assert evaluate(config(),{},fetched=False).state=="pending"
    assert not render(config(when_missing="hide"),{},None,"第 1 块",None,None)
    with pytest.raises(ValueError,match="历史来源未接入"):
        render(config(when_missing="block"),{},None,"第 1 块",None,None)
    output=render(config(),{},None,"第 1 块",None,None)
    assert output==["历史来源未接入；不引用或补猜历史。",""]
    assert preview(config(),data(),fetched=False)["paragraphs"]==[]


@pytest.mark.parametrize("body", ["{other::total}", "身处 {row._internal}", "{unknown}", "见下表", "新行\n另起", "{row.content}"])
def test_rejects_unknown_cross_metrics_private_payloads_and_unsafe_templates(body):
    with pytest.raises(ValueError):
        validate(config(paragraph_text=body))


def test_real_artifacts_one_paragraph_per_object_and_located_anchors(tmp_path):
    profile=tmp_path/"case"
    profile.mkdir()
    report={"title":"合成逐项说明","chapters":[{"id":"c","number":1,"title":"核对","sections":[
        {"id":"s","title":"正文","renderer":"table_section","metrics":["m"]}]}],
        "outputs":{fmt:[{"key":fmt,"filename":f"actual.{ext}"}]
                   for fmt,ext in (("markdown","md"),("html","html"),("docx","docx"))}}
    write_profile(profile,{"data":{},"metrics":{"metrics":[]},"report":report,
        "render":{"content_templates":{"sections":{"s":{"blocks":[config()]}}}}})
    source={"metric_results":{"m":data()}}
    plan=prepare_artifacts(load_profile(str(profile)),load_report_spec(str(profile)),source)
    assert [slot.slot for slot in plan.prose]==["evidence:lead", "evidence:1","evidence:2","evidence:3","evidence:4","evidence:tail"]
    with publishing(plan.prose):
        paths={fmt:renderer(source,{},tmp_path/fmt,str(profile)) for fmt,renderer in (
            ("markdown",render_all_markdown),("html",render_all_html),("docx",render_all_docx))}
    artifact=Document(paths["docx"]["docx"])
    title=[p.text for p in artifact.paragraphs if p.text.startswith("对象")]
    assert title==text_rows(evaluate(config(),data()))[1:-1]
    assert not any(p._p.xpath(".//w:br") for p in artifact.paragraphs if p.text.startswith("对象"))
    tree=html.fromstring(paths["html"]["html"].read_bytes())
    assert [p.text_content() for p in tree.xpath("//p") if p.text_content().startswith("对象")]==title
    good=read_artifacts(plan,paths)
    assert len(good)==18 and all(x["status"]=="verified" for x in good),good
    slot, field=next((slot, field) for slot in plan.prose for field in slot.fields if field.value=="9")
    anchor=field.anchor
    md=paths["markdown"]["markdown"]
    marked=f'<span data-dat-fact="{anchor}">9</span>'
    assert marked in md.read_text()
    md.write_text(md.read_text().replace(marked,marked.replace(">9<",">99<"),1))
    findings=read_artifacts(plan,paths)
    bad=[x for x in findings if x["status"]=="mismatch"]
    assert len(bad)==1 and bad[0]["format"]=="markdown" and f'第 {slot.slot.split(":")[-1]} 段' in bad[0]["table"]
