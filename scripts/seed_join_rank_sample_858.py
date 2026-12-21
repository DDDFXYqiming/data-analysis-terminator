#!/usr/bin/env python3
"""Create the synthetic gallery profile for replaying #858."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

from terminator.api.profiles_io import write_profile
from terminator.data import dataset

FIELDS = ("record", "scenario", "side", "exhibit", "label", "amount")
KEY, VALUE = "exhibit_code", "talks"
METRIC, LONG_METRIC = "gallery_join", "gallery_long_join"
FRONT, TAIL, TIED, TIED_TAIL, GAP, LONG = ("位置前段", "位置后段", "名次前段", "名次后段", "名次空档", "长名单分页")
SHEET = "完整关联"
DETAIL = ("展品编号", "参观次数", "讲解次数")


def aggregate(id, scenario, side):
    return {"id":id, "module":"aggregate",
            "dimensions":[{"key":"code","field":"exhibit"}],
            "measures":[{"key":"n","op":"sum","field":"amount","unit":"次","precision":4}],
            "filters":[{"field":"scenario","op":"eq","value":scenario},{"field":"side","op":"eq","value":side}],
            "sort":[{"key":"code","order":"desc" if side=="right" else "asc"}]}


def join(id, left, right):
    return {"id":id,"module":"result_key_join","inputs":{"left":left,"right":right},
            "join_keys":[KEY],"join_left_rows":"items","join_right_rows":"items",
            "join_left_keys":["code"],"join_right_keys":["code"],
            "join_left_columns":["n=visits"],"join_right_columns":[f"n={VALUE}"],
            "join_mode":"left","join_sort":VALUE,"join_direction":"desc"}


def fixture(dataset_id):
    key, left, right = ({"key":k,"label":label,**({"format":"int"} if k!=KEY else {})}
                        for k,label in zip((KEY,"visits",VALUE),DETAIL,strict=True))

    def table(title, start, stop, ties="position", metric=METRIC):
        out = {"type":"table","metric":metric,"rows":"rows","title":title,"limit":1,"repeat_headers":True,
               "table_order":{"key":VALUE,"direction":"desc"},"columns":[key,right,left] if title==TAIL else [key,left,right],
               "table_rank_window":{"start":start,"stop":stop,"ties":ties,"identity":KEY}}
        if metric == METRIC and title != GAP:
            out["verify_with_ledger"]=SHEET
        if metric == LONG_METRIC:
            out["word_pagination"]={"data_rows":"keep_short"}
        return out

    return {
        "data":{"engine":"duckdb","adapter":"field_pool","dataset_id":dataset_id,"required_fields":list(FIELDS),
                "field_types":{**dict.fromkeys(FIELDS,"keyword"),"amount":"number"},
                "identity_fields":["record"],"no_empty_fields":["record","scenario","side","exhibit"]},
        "metrics":{"metrics":[aggregate("visits","small","left"),aggregate("talks","small","right"),
                     join(METRIC,"visits","talks"),
                     aggregate("long_visits","layout","left"),aggregate("long_talks","layout","right"),
                     join(LONG_METRIC,"long_visits","long_talks")]},
        "report":{"title":"展览馆关联榜单（合成）","heading_titles":"plain-v2","chapters":[
                    {"id":"c","number":1,"title":"展品关联","sections":[
                     {"id":"rank","title":"同源前后分段","renderer":"table_section","metrics":[METRIC]},
                     {"id":"long_rank","title":"打印版式","renderer":"table_section","metrics":[LONG_METRIC]}]}],
                  "outputs":{kind:[{"key":kind,"filename":f"gallery_join.{ext}"}]
                             for kind,ext in (("docx","docx"),("html","html"),("markdown","md"))}},
        "render":{"docx":{"preset":"formal","numbering":{"enabled":True},
                          "page":{"size":"A4","margin_cm":[2,2,2,2]},
                          "table":{"font_size":12,"line_spacing_pt":19,"repeat_header_row":True}},
                  "ledger_filename":"gallery_join.xlsx",
                  "ledgers":{"gallery":{"metric":METRIC,"sheets":[{"sheet_name":SHEET,"rows":"rows",
                    "columns":[key,left,right],"strict_row_source":True,"limit_unbounded":True}]}},
                  "content_templates":{"sections":{"rank":{"blocks":[
                    {"type":"text","text":f"文内核对 {{table_ref:{FRONT}}} 与 {{table_ref:{TAIL}}}。"},
                    table(FRONT,1,2), table(TAIL,3,None),
                    table(TIED,1,2,"competition"),table(TIED_TAIL,3,None,"competition"),table(GAP,3,3,"competition"),
                  ]},"long_rank":{"blocks":[table(LONG,1,None,metric=LONG_METRIC)]}}}},
    }


def rows():
    labels = ["齿轮","同名展品","同名展品","皮带轮","测量仪","留档件"]
    origin = [("A%02d"%i,n) for i,n in enumerate((100,90,70,60,50,40),1)]
    for code,n in origin:
        yield ("V-"+code,"small","left",code,labels[int(code[1:])-1],n)
    for code,n in (("A03",8),("A05",0),("A02",8),("A01",12),("A04",2)):
        yield ("T-"+code,"small","right",code,labels[int(code[1:])-1],n)
    for i in range(1,47):
        code = f"LAY-{i:03} " + "陈列说明用于检查实际跨页表头和边界行。" * 3 + f" END-{i:03}"
        yield (f"P-V-{i}","layout","left",code,"版式记录",100-i)
        yield (f"P-T-{i}","layout","right",code,"版式记录",100-i)


def write_rows(path, values):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer=csv.writer(stream)
        writer.writerow(FIELDS)
        writer.writerows(values)


def seed(profile):
    profile.mkdir(parents=True,exist_ok=False)
    data = fixture(dataset.new_id())
    write_profile(profile,data)
    initial=profile.parent/"initial-858.csv"
    write_rows(initial,rows())
    return dataset.import_local(profile,data["data"],initial,replace=False,expected=0)["dataset"]


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile",type=Path)
    path=parser.parse_args().profile
    print(seed(path))
    write_rows(path.parent/"append-858.csv",[("T2-A04","small","right","A04","皮带轮",13)])
