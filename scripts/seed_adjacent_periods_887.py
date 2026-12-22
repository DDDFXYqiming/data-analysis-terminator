#!/usr/bin/env python3
"""A public synthetic adjacent-month example; creates a new isolated dataset."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

from terminator.api.profiles_io import write_profile
from terminator.data import dataset

FIELDS=("id","kind","site","device","period","flag","quantity")
TARGET="site_period_changes"
EXAMPLES=(("A","x",(10,15,0)),("A","y",(0,8,10)),("A","z",(8,10,15)),("B","x",(6,None,12)))
MONTHS=("2026-02","2026-03","2026-04")
COLUMNS=(("site","园区"),("device","设备"),("current_month","当前月份"),("before","上期量"),
         ("after","本期量"),("delta","差量"),("delta_pct","环比（%）"),("state_label","比较状态"),
         ("reason","核对说明"))
SHEET="完整相邻比较"


def aggregate(id, grain, measures, kind):
    return {"id":id,"module":"aggregate",
            "dimensions":[{"key":f,"field":f} for f in grain],"measures":measures,
            "filters":[{"field":"kind","op":"eq","value":kind}]}


def fixture(data_id):
    return {
        "data":{"engine":"duckdb","adapter":"field_pool","dataset_id":data_id,"required_fields":list(FIELDS),
                "field_types":{**dict.fromkeys(FIELDS,"keyword"),"flag":"integer","quantity":"integer"},
                "identity_fields":["id"],"no_empty_fields":["id","site","period"]},
        "metrics":{"metrics":[
            aggregate("monthly_observations",("site","device","period"),[{"key":"quantity","op":"sum","field":"quantity","unit":"件"}],"fact"),
            aggregate("monthly_receipts",("site","period"),[{"key":"receipts","op":"count"},{"key":"reported","op":"sum","field":"flag"}],"receipt"),
        ]},
        "report":{"title":"合成巡检｜相邻自然月","chapters":[{"id":"analysis","number":1,"title":"周期对照",
            "sections":[{"id":"changes","title":"园区相邻期变化","renderer":"table_section","metrics":[TARGET]}]}],
            "outputs":{k:[{"key":k,"filename":f"adjacent_887.{ext}"}] for k,ext in (("docx","docx"),("markdown","md"))}},
        "render":{"ledger_filename":"adjacent_887.xlsx","ledgers":{"all":{"metric":TARGET,"sheets":[{
            "sheet_name":SHEET,"rows":"adjacent_rows","columns":[{"key":k,"label":v} for k,v in COLUMNS],
            "strict_row_source":True,"limit_unbounded":True}]}},
            "content_templates":{"sections":{"changes":{"blocks":[{"type":"table","metric":TARGET,
                "rows":"adjacent_rows","title":"A 园区关键行","columns":[{"key":k,"label":v} for k,v in COLUMNS],
                "row_filter":{"key":"site","op":"contains","value":"A"},"limit":8,"verify_with_ledger":SHEET}]}}}},
    }


def comparison():
    return {"id":TARGET,"module":"period_decomposition","inputs":{"facts":"monthly_observations","reporting":"monthly_receipts"},
            "adjacent_periods":True,"adjacent_keys":["site","device"],"adjacent_reporting_keys":["site"],
            "adjacent_period_key":"period","adjacent_value":"quantity","adjacent_receipt_count":"receipts",
            "adjacent_reported":"reported","adjacent_unit":"件","adjacent_threshold_pct":25,"adjacent_flag_first":True}


def records(low_frequency=0, corrected=False, fifth=False):
    n=0
    for site,device,values in EXAMPLES:
        for month,count in zip(MONTHS,values,strict=True):
            if count is None:
                continue
            for _ in range(count):
                n+=1
                yield (f"v-{n}","fact",site,device,month,"",1)
            if count==0:  # Include an explicitly reported zero-quantity key in the fact grain.
                yield (f"z-{site}-{device}-{month}","fact",site,device,month,"",0)
    for i in range(low_frequency):
        yield (f"low-f-{i}","fact","C",f"{i:05}",MONTHS[0],"",1)
        if i%2==0:
            yield (f"low-m-{i}","fact","C",f"{i:05}",MONTHS[1],"",2)
        else:
            yield (f"low-a-{i}","fact","C",f"{i:05}",MONTHS[2],"",1)
    for site in (["A","B","C"] if low_frequency else ["A","B"]):
        for m in MONTHS:
            flag=int(corrected or (site,m)!=("B",MONTHS[1]))
            yield (f"r-{site}-{m}","receipt",site,"",m,flag,"")
    if fifth:
        yield ("extra-five","fact","A","x","2026-05","",2)
        yield ("extra-r-a","receipt","A","","2026-05",1,"")
        yield ("extra-r-b","receipt","B","","2026-05",1,"")


def write_csv(path, values):
    with path.open("x", encoding="utf-8", newline="") as f:
        writer=csv.writer(f); writer.writerow(FIELDS);writer.writerows(values)


def seed(profile, amount=0, *, include_comparison=True):
    profile.mkdir(parents=True,exist_ok=False)
    parts=fixture(dataset.new_id())
    if include_comparison:
        parts["metrics"]["metrics"].append(comparison())
    write_profile(profile,parts)
    src=profile.parent/"initial-adjacent-887.csv"
    write_csv(src,records(amount))
    return dataset.import_local(profile,parts["data"],src,replace=False,expected=0)["dataset"]


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("profile",type=Path)
    cli.add_argument("--low-frequency",type=int,choices=(0,2000),default=0)
    args=cli.parse_args()
    print(seed(args.profile,args.low_frequency))
    write_csv(args.profile.parent/"corrected-adjacent-887.csv",records(args.low_frequency,corrected=True,fifth=True))
