"""Independent checks for the #857/#858 shared synthetic document fixture.

CLI: python tests/test_synthetic_inspection_858.py PHASE WORD EXCEL [--pdf PDF]
Use actual downloaded files for the CLI, not preview responses.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import re
import subprocess
import importlib.util

import pytest
import yaml
from docx import Document
from docx.oxml.ns import qn
from openpyxl import load_workbook

from terminator.config.profile import report_spec_from_profile
from terminator.render.long_series import align
from terminator.render.markdown import build_markdown_content
from terminator.render.matrix_chart import view, word_panels
from terminator.render.share_charts import stack_shares

FIXTURE = Path(__file__).parents[1] / "profiles" / "synthetic_inspection"
FIGURES = ("业务期横向排名", "设备类型分面趋势", "比较期构成百分比",
           "可比站点变化量排名", "设备类型站点行归一矩阵")
KEY = ("period", "site", "device_type")


def seed():
    spec = importlib.util.spec_from_file_location("inspection_seed_858", FIXTURE / "seed.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parts():
    raw = {name: yaml.safe_load((FIXTURE / f"{name}.yaml").read_bytes())
           for name in ("data", "metrics", "report", "document", "workbook")}
    assert not set(raw["document"]) & set(raw["workbook"])
    raw["render"] = {**raw["document"], **raw["workbook"]}
    return raw


def independent(phase):
    """Count the public source observations, not library exports or API totals."""
    here = seed()
    rows = list(here.INITIAL) + (list(here.APPEND) if phase == "appended" else [])
    monthly, by_type_month, by_type_site, all_keys, values = Counter(), Counter(), Counter(), Counter(), defaultdict(list)
    for _, _, site, typ, _, _, period, _, _, _, _, reading, *_ in rows:
        monthly[period] += 1
        by_type_month[period, typ] += 1
        by_type_site[typ, site] += 1
        all_keys[period, site, typ] += 1
        if reading not in (None, ""):
            values[period, site, typ].append(float(reading))
    return monthly, by_type_month, by_type_site, all_keys, values


def application_contract():
    monthly, totals, regions, keys, reading = independent("appended")

    def exact(items):
        return {"items": items, "engine": "duckdb", "complete": True, "approximate": False, "groups": len(items)}

    return {
        "inspection_total": {"total": sum(monthly.values())},
        "inspection_month": exact([{"period": m, "record_count": n} for m, n in monthly.items()]),
        "inspection_volume": exact([dict(zip(KEY, k), record_count=n) for k, n in keys.items()]),
        "inspection_site_type": exact([{"device_type": t, "site": s, "record_count": v} for (t, s), v in regions.items()]),
        "inspection_wide": {"rows": [dict(zip(KEY, k), record_count=n,
            avg_reading=(sum(reading[k])/len(reading[k]) if reading[k] else None), valid_readings=len(reading[k]))
                                   for k, n in keys.items()], "complete": True},
        "inspection_anomaly": {"rows": [{"site": "WEST", "device_type": "Pump", "before": 2, "after": 1, "delta": -1},
                                      {"site": "EAST", "device_type": "Pump", "before": 2, "after": 2, "delta": 0},
                                      {"site": "WEST", "device_type": "Fan", "before": 1, "after": None, "delta": None}]},
    }


def blocks(config):
    return config["document"]["content_templates"]["sections"]


def markup(config, data, fmt="markdown"):
    spec = report_spec_from_profile(config)
    source = data.get("metric_results", data)
    raw = {ch.id: source for ch in spec.chapters}
    target = getattr(spec, fmt + "_outputs")[0]
    renderer = {**config["document"]["content_templates"], "numbering": config["document"]["docx"]["numbering"],
                "_output_target": fmt, "_chart_paper_width": 13.8}
    return build_markdown_content(spec, target, {"metric_results": source, "raw":raw}, {}, renderer)


def test_shared_layout_charts_preserve_grain_and_denominators():
    cfg = parts()
    sections = blocks(cfg)
    source = application_contract()
    line = sections["volume_chart"]["blocks"][0]
    assert line["chart_options"]["line_layout"] == "facet" and line["chart_options"]["facet_scale"] == "shared"
    assert align(source[line["metric"]]["items"], line["label"], line["chart_options"]["series_field"], line["value"], True) == (
        ["2026-01", "2026-02"], {"Fan": [2, 1], "Pump": [4, 3]}, "")
    stacked, change, matrix = sections["comparison_charts"]["blocks"][:3]
    groups, bins, partial = stack_shares(source[stacked["metric"]],source[stacked["metric"]]["items"],
                                       stacked["label"],stacked["group"],stacked["value"],0)
    assert groups == ["Fan","Pump"] and not partial
    assert bins == [("2026-01",{"Fan":2,"Pump":4},6,""),("2026-02",{"Fan":1,"Pump":3},4,"")]
    image = view(source[matrix["metric"]],matrix)
    assert image.rows == ["Fan","Pump"] and image.cols == ["EAST","WEST"] and image.bounds == (0,100)
    assert image.values[0] == pytest.approx([200/3,100/3])
    assert image.values[1] == pytest.approx([400/7,300/7])
    assert word_panels(image,13.8) == [(0,2,0,2)]
    assert change["metric"] == "inspection_anomaly" and change["value"] == "delta"
    assert any(r["site"]=="WEST" and r["device_type"]=="Fan" and r["delta"] is None
               for r in source[change["metric"]]["rows"])


def test_move_section_recomputes_only_explicit_captions_and_bindings():
    cfg = parts()
    data = application_contract()
    baseline = markup(cfg,data)
    incoming = deepcopy(cfg)
    new = incoming["report"]["chapters"][0]["sections"]
    new.reverse()
    moved = markup(incoming,data)
    injected = deepcopy(cfg)
    extra={"id":"retained_comparison","title":"临时对照","renderer":"table_section","metrics":["inspection_month"]}
    injected["report"]["chapters"][0]["sections"].insert(0,extra)
    ordinary=deepcopy(blocks(injected)["findings"]["blocks"][4])
    ordinary["title"]="临时对照图"
    blocks(injected)["retained_comparison"]={"blocks":[ordinary]}
    inserted=markup(injected,data)
    assert "图 1-1 临时对照图" in inserted and "图 1-3 设备类型分面趋势" in inserted
    assert "文内倒查 图 1-2、图 1-3 与 表 1-1" in inserted
    injected["report"]["chapters"][0]["sections"].pop(0)
    assert markup(injected,data)==baseline
    assert "图 1-1 业务期横向排名" in baseline and "图 1-2 设备类型分面趋势" in baseline
    assert "图 2-1 比较期构成百分比" in baseline
    assert "图 1-1 设备类型分面趋势" in moved and "图 1-2 业务期横向排名" in moved
    assert "文内倒查 图 1-1、图 1-2 与 表 1-1" in baseline
    assert "文内倒查 图 1-2、图 1-1 与 表 1-1" in moved
    for result in (baseline, moved):
        assert "对象月 2026年1月 排名 1，巡检 6 条。" in result
        assert "对象月 2026年2月 排名 2，巡检 4 条。" in result
        assert "999 条" in result and "手写内容待核对" in result
        assert "独立分母 10 条" in result
        assert "{figure_ref" not in result and "{table_ref" not in result


def test_change_explicit_count_scope_preserves_local_exceptions_and_review():
    from terminator.api.metric_scope_migration import Plan, observations

    cfg=parts()
    data=application_contract()
    valid=sum(len(values) for values in independent("appended")[-1].values())
    data["inspection_all_readings"]={"values":{"valid_readings":valid}}
    plan=Plan(cfg,"inspection_total","inspection_all_readings","巡检计数",
              "独立全期巡检量","全期有有效读数的记录",{"total":"values.valid_readings"},
              (observations(data["inspection_total"]),observations(data["inspection_all_readings"])))
    editable=[u for u in plan.uses if u.edits]
    assert {u.area for u in editable} >= {"章节概要","正文引用","发现"}
    assert any(u.area=="人工待核" for u in plan.uses)
    keep=[u.id for u in editable if "巡检量前段" in u.label or u.area=="发现"]
    assert len(keep)==2
    draft=plan.apply([u.id for u in editable if u.id not in keep],keep)
    rendered=markup({**cfg,**draft,"document":draft["render"]},data)
    assert "巡检计数：9 条" in rendered and "独立分母 10 条" in rendered
    assert "全部巡检 10 条" in rendered and "动作：复核所选巡检计数 9 条" in rendered
    assert "当前独立引用量 9 条" in rendered and "999 条" in rendered
    assert draft["render"]["ledgers"]==cfg["render"]["ledgers"]


def workbook_read(path, phase):
    # Resolve by the stable metric/row set and the real workbook directories,
    # not by the editable worksheet name or a lookalike's visible headers.
    with path.open("rb") as stream:
        book = load_workbook(stream, read_only=False)
        technical = book["目录"]
        fields = {cell.value: cell.column - 1 for cell in technical[1]}
        targets = [row[fields["打开工作表"]].hyperlink for row in technical.iter_rows(min_row=2)
                   if row[fields["指标"]].value == "inspection_wide" and row[fields["行集"]].value == "rows"]
        assert len(targets) == 1 and targets[0], "wide-sheet directory entry missing or ambiguous"
        link = targets[0]
        loc = re.fullmatch(r"'((?:[^']|'')+)'!\$?A\$?([1-9][0-9]*)", link.location or "")
        assert not link.target and loc, "wide-sheet entry is not an internal worksheet header link"
        title, header = loc[1].replace("''", "'"), int(loc[2]) - 1
        assert any(cell.hyperlink and not cell.hyperlink.target and cell.hyperlink.location == link.location
                   for cell, *_ in book["业务目录"].iter_rows(min_row=2)), "business index does not link the wide sheet"
        sheet = list(book[title].values)
    cols=[str(c).split("（")[0] for c in sheet[header]]
    order=[cols.index(c) for c in ("业务期","站点","设备类型")]
    keys = {tuple(row[i] for i in order) for row in sheet[header+1:] if row[order[0]] in ("2026-01","2026-02")}
    monthly, _, _, full, _ = independent(phase)
    assert keys == set(full), (keys,full)
    book.close()
    return {"keys":sorted(keys),"monthly":dict(monthly),"worksheet":title}


def verify_artifacts(phase, word, excel, pdf=None, markdown=None, html=None):
    doc=Document(word)
    book=workbook_read(excel,phase)
    paragraphs=[p.text for p in doc.paragraphs]
    body="\n".join(paragraphs)
    all_contents=body+"\n"+"\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    assert all(s in all_contents for s in ("巡检量前段","巡检量后段","巡检同键宽表","手写内容待核对","固定假设"))
    months = book["monthly"]
    assert len([p for p in paragraphs if p.startswith("对象月 ")]) == len(months)
    assert f"独立分母 {sum(months.values())} 条" in body
    assert "{table_ref" not in body and "{figure_ref" not in body
    assert any("999 条" in p for p in paragraphs)
    assert "缺期或待核对" in all_contents
    main=[t for t in doc.tables if t.rows and len(t.columns)==9 and "巡检同键宽表" in t.rows[0].cells[0].text]
    assert main, "fixed-width body evidence table not present"
    ret={"logical_titles":{f:sum(p.endswith(f) and re.match(r"^图 \d",p) is not None for p in paragraphs) for f in FIGURES},
         "physical_drawings":len(doc.inline_shapes),"body_tables":len(doc.tables),"xlsx":book}
    for table in main:
        header=next(r for r in table.rows if r.cells[0].text=="业务期")
        assert header._tr.trPr.find(qn("w:tblHeader")) is not None
        assert all(r._tr.trPr.find(qn("w:cantSplit")) is not None for r in table.rows)
    if phase=="appended":
        rows=[[c.text for c in row.cells] for t in main for row in t.rows if row.cells[0].text.startswith("2026-")]
        assert all(value==1 for value in ret["logical_titles"].values()) and ret["physical_drawings"]==5
        assert len(main)==2 and "续表 2/2" in main[1].rows[0].cells[0].text
        assert any(r[:3]==["2026-02","WEST","Pump"] and float(r[3])==0 for r in rows)
        assert not any(r[:3]==["2026-02","WEST","Fan"] for r in rows)
        assert any(r[:3]==["2026-02","EAST","Fan"] and r[5]=="—" for r in rows)
    if pdf:
        pages=subprocess.check_output(["pdftotext","-raw",str(pdf),"-"],text=True).split("\f")
        raw=["".join(p.split()) for p in pages if p.strip()]
        evidence=[i+1 for i,p in enumerate(raw) if "平均读数" in p and "有效读数" in p]
        continuations=[i+1 for i,p in enumerate(raw) if "巡检同键宽表（续表2/2）" in p or "巡检同键宽表(续表2/2)" in p]
        assert len(raw)>1 and evidence, "PDF page evidence missing"
        ret.update(actual_pages=len(raw),wide_header_pages=evidence,continuation_pages=continuations)
        if phase=="appended":
            assert continuations and set(continuations) <= set(evidence)
    for key,path in (("markdown",markdown),("html",html)):
        if path:
            content=Path(path).read_text(encoding="utf-8")
            assert "巡检同键宽表" in content and "设备类型分面趋势" in content and "999 条" in content
            assert "{figure_ref:" not in content and "{table_ref:" not in content
            ret[key]="visible title, value trace, no unresolved explicit reference"
    return ret


if __name__=="__main__":
    import json
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("phase",choices=("initial","appended"))
    cli.add_argument("word",type=Path)
    cli.add_argument("excel",type=Path)
    for option in ("pdf","markdown","html"):
        cli.add_argument("--"+option,type=Path)
    input=cli.parse_args()
    print(json.dumps(verify_artifacts(input.phase,input.word,input.excel,input.pdf,input.markdown,input.html),
                     ensure_ascii=False,indent=2))
