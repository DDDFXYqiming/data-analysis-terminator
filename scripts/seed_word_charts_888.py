#!/usr/bin/env python3
"""Write the portable #888 profile archive plus a separate synthetic source CSV."""
from __future__ import annotations

import argparse
import csv
from itertools import count
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import yaml

FIELDS = ("id", "kind", "device", "ordinal", "state", "site", "period", "reading", "change")
PROFILE = "synthetic_word_charts"
STATES = ("Good", "Review", "Open", "Closed")
FACET = "Facet stations"
BAR = "Tall devices"


def observations():
    ident = count(1)
    for kind, size in (("short", 24), ("long", 17)):
        for n in range(1, size+1):
            device = f"Device {n:02}" if kind == "short" else f"{n:02} 北区合成设备的较长显示名称跨行核验"
            for col, state in enumerate(STATES):
                if n == 3 and col == 3:
                    continue  # an unknown cell, unlike the known zero in row 1
                reading = 0 if n == 2 else (n+col) if col else 0
                yield (next(ident), kind, device, n, state, "", "", reading, "")
    for site, values, changes in [
        ("North", [20,24,29,21], [None,20,20.83,-27.59]),
        ("South", [0,7,5,10], [None,999,-28.57,100]),
        ("West", [5,10,11,12], [None,100,10,9.09]),
    ]:
        for month, (value, rate) in enumerate(zip(values,changes,strict=True),1):
            yield (next(ident), "trend", "", 0, "", site, f"2026-{month:02}", value, rate)
    for n in range(1,25):
        yield (next(ident), "bars", f"Rack {n:02}", n, "", "", "", 4+n, "")


def parts(orientation="portrait", *, legacy=False):
    def agg(id, kind, dims, *, top=None, rates=False):
        measures = [{"key": "n", "field": "reading", "op": "sum"}]
        if rates:
            measures.append({"key":"change_pct","field":"change","op":"avg"})
        return {"id":id,"module":"aggregate","dimensions":[{"key":v,"field":v} for v in dims],
                "filters":[{"field":"kind","op":"eq","value":kind}]+
                ([{"field":"ordinal","op":"lte","value":top}] if top is not None else []),
                "measures":measures}

    sizes = (16,17,24)
    metrics = [agg(f"m{n}","short",("device","state"),top=n) for n in sizes] + [
        agg("long","long",("device","state")),agg("trend","trend",("site","period"),rates=True),
        agg("tall","bars",("device",)),
    ]
    def heat(mid, title, **options):
        return {"type":"chart","chart_type":"heat","title":title,"rows":"items","metric":mid,
                "row_key":"device","col_key":"state","value":"n",
                "lead":f"Lead for {title}", "note":f"Note for {title}",
                "chart_options": {k:v for k,v in options.items() if not legacy or not k.startswith("word_")},
                **({} if legacy else {"word_pagination":{"figure_group":True}})}

    charts = [heat(f"m{n}",f"Matrix {n}",word_matrix_mode="fit",matrix_scale="row_percent") for n in sizes]
    charts[1]["chart_options"].update({} if legacy else {"word_matrix_mode":"auto"})
    charts.append(heat("long","Matrix long labels",word_matrix_mode="manual",word_matrix_rows=7,word_matrix_cols=4))
    group = {} if legacy else {"word_pagination":{"figure_group":True}}
    trend = {"type":"chart","chart_type":"line","metric":"trend","title":FACET,"rows":"items","label":"period","value":"n",
             "lead":"Lead for facet station chart", "note":"Note for facet station chart", **group,
             "chart_options":{"series_field":"site","line_layout":"facet","facet_scale":"shared"},
             "chart_annotation":{"binding":["trend","items","period","n","site"],"change_field":"change_pct","points":[
                 {"series":"North","label":"2026-02","note":"Non-extreme escalation"},
                 {"series":"South","label":"2026-02","note":"No baseline"},
                 {"series":"West","label":"2026-03","note":"Review after recovery"}]}}
    filler = [{"type":"text","text":"Filler "+("material for the same page layout check " * 4).strip()}
              for _ in range(6)]
    tall = {"type":"chart","chart_type":"barh","metric":"tall","title":BAR,"rows":"items","label":"device","value":"n",
            "lead":"Lead for tall devices", "note":"Note for tall devices",**group}
    return {
        "data":{"engine":"duckdb","adapter":"field_pool","identity_fields":["id"],"required_fields":list(FIELDS),
                "field_types":{**dict.fromkeys(FIELDS,"keyword"),"ordinal":"integer","reading":"number","change":"number"}},
        "metrics":{"metrics":metrics},
        "report":{"title":"Synthetic chart placement","heading_titles":"plain-v2","chapters":[
            {"id":"c1","number":1,"title":"Chart layout","sections":[
                {"id":"s1","title":"Matrices","renderer":"table_section","metrics":[f"m{n}" for n in sizes]+["long"]},
                {"id":"s2","title":"Facets and tall chart","renderer":"table_section","metrics":["trend","tall"]}]}],
            "outputs":{"docx":[{"key":"word","filename":"charts.docx"}],"html":[{"key":"html","filename":"charts.html"}]}},
        "render":{"docx":{"preset":"formal","numbering":{"enabled":True,"by_chapter":True},
                         "page":{"size":"A4","orientation":orientation,"margin_cm":[2.5,2.5,2.5,2.5]},
                         "fonts":{"body":{"asiatype":"Noto Sans CJK SC","latin":"Liberation Sans","size":11,"line_spacing_pt":17}}},
                  "content_templates":{"sections":{
                      "s1":{"blocks":[{"type":"text","text":"Matrices on the same source."},*charts,
                                      {"type":"text","text":"See {figure_ref:Matrix 24} for the identical matrix."}]},
                      "s2":{"blocks":[trend,*filler,tall]},
                  }}},
    }


class _ProfileDumper(yaml.SafeDumper):
    # Profile ZIP imports intentionally reject aliases.
    def ignore_aliases(self, data):
        return True


def seed(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    with (out / "charts.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer=csv.writer(f)
        writer.writerow(FIELDS)
        writer.writerows(observations())
    for orientation in ("portrait","landscape"):
        with ZipFile(out/f"word-charts-{orientation}.zip","x",compression=ZIP_DEFLATED) as archive:
            for key, value in parts(orientation).items():
                archive.writestr(f"{PROFILE}_{orientation}/{key}.yaml",yaml.dump(value,Dumper=_ProfileDumper,allow_unicode=True,sort_keys=False))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    seed(parser.parse_args().output)
