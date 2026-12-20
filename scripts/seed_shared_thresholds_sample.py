#!/usr/bin/env python3
"""Seed two synthetic business domains on independent local DAT profiles."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.api.profiles_io import write_profile
from terminator.data import dataset

DOMAINS = {
    "device": ("设备工单", "wait_hours", "小时", 24, "da"),
    "orders": ("门店订单", "order_amount", "元", 10, "0d"),
}
RULE = "business_threshold"
SECTION = "共享口径复核"
FILE = "threshold_sample"
OVERALL, REGIONS, MONTHS, UNBOUND = ("全量复算", "按地区复算", "按月复算", "未绑定旧项")
ALL_SHEETS = (OVERALL, REGIONS, MONTHS, UNBOUND)


def profile_name(kind):
    return f"shared_threshold_{kind}"


def parts(kind):
    label, field, unit, boundary, signature = DOMAINS[kind]
    metric_specs = (("overall", None, OVERALL), ("regions", "area", REGIONS),
                    ("months", "period", MONTHS), ("unbound", None, UNBOUND))
    bindings = []
    metrics = []
    blocks = []
    ledgers = {}
    for mid, group, sheet in metric_specs:
        baseline = {"key": "baseline", "op": "count"}
        members = [
            {"key": "hit", "op": "count"},
            {"key": "valid", "op": "present", "field": field},
            baseline,
        ]
        if mid == "unbound":
            members[0]["where"] = [{"field": field, "op": "gt", "value": boundary}]
            del members[-1]
        else:
            for measure, mode in (("hit", "follow"), ("baseline", "baseline")):
                bindings.append({"metric": mid, "measure": measure, "denominator": "valid", "mode": mode})
        metrics.append({
            "id": mid, "module": "aggregate", "title": sheet,
            "dimensions": [{"key": group, "field": group}] if group else [],
            "measures": members, "sort": [{"key": group, "order": "asc"}] if group else [],
        })
        columns = ([{"key": group, "label": {"area": "地区", "period": "月份"}[group]}] if group else []) + [
            {"key": "hit", "label": "命中"},
            {"key": "valid", "label": "有效"},
        ]
        if mid != "unbound":
            columns.append({"key": "baseline", "label": "基准对照"})
        blocks.append({"type": "table", "title": sheet, "metric": mid, "rows": "items",
                       "columns": columns, "verify_with_ledger": sheet})
        ledgers[mid] = {"metric": mid, "sheets": [
            {"sheet_name": sheet, "rows": "items", "columns": columns, "limit_unbounded": True}]}
    fields = {"id":"keyword", "period":"keyword", "area":"keyword", field:"integer"}
    return {
        "data": {"engine":"duckdb", "adapter":"field_pool", "dataset_id":"ds_" + signature*16,
                 "required_fields": list(fields), "field_types":fields, "month_field":"period",
                 "identity_fields":["id"], "no_empty_fields":["id","area","period"]},
        "metrics": {"metrics": metrics, "shared_thresholds":[{
            "id":RULE,"label":f"{label}数值阈值","field":field,"unit":unit,
            "baseline":{"op":"gt","value":boundary},"bindings":bindings,
        }]},
        "report": {"title":f"{label}共享规则（合成）","heading_titles":"plain-v2",
                   "chapters":[{"id":"c","title":"阈值样例","sections":[
                       {"id":"s","title":SECTION,"renderer":"table_section","metrics":[m["id"] for m in metrics]}]}],
                   "outputs":{fmt:[{"key":fmt,"filename":f"{FILE}.{ext}"}]
                              for fmt,ext in (("docx","docx"),("html","html"),("markdown","md"))}},
        "render": {"docx":{"preset":"formal","numbering":{"enabled":True}},
                   "ledger_directory":True,"ledger_filename":FILE+".xlsx","ledgers":ledgers,
                   "content_templates":{"sections":{"s":{"blocks":blocks}}}},
    }


def input_rows(kind, *, append=False, invalid=False):
    _label,_field,_unit,boundary,_signature = DOMAINS[kind]
    if invalid:
        return [("invalid1","2026-02","甲区","不是数值")]
    if append:
        return [("b1","2026-02","甲区",boundary),("b2","2026-02","丙区",None)]
    return [("a0","2026-01","真零",0),("a1","2026-01","甲区",boundary),
            ("a2","2026-01","甲区",boundary+1),("a3","2026-01","乙区",boundary),
            ("a4","2026-01","乙区",boundary+9),("a5","2026-01","缺报",None)]


def write_csv(path, kind, *, append=False, invalid=False):
    with path.open("x", newline="", encoding="utf-8-sig") as file:
        writer=csv.writer(file)
        writer.writerow(("id","period","area",DOMAINS[kind][1]))
        writer.writerows(input_rows(kind,append=append,invalid=invalid))


def seed(profile: Path, kind: str, *, declare: bool = True):
    profile.mkdir(parents=True, exist_ok=False)
    cfg = parts(kind)
    if not declare:
        cfg["metrics"].pop("shared_thresholds")
    write_profile(profile, cfg)
    with TemporaryDirectory(prefix="dat-share-rule-807-") as tmp:
        path=Path(tmp)/"initial.csv"
        write_csv(path,kind)
        return dataset.import_local(profile,cfg["data"],path,replace=False,expected=0)["dataset"]


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("kind",choices=DOMAINS)
    cli.add_argument("--append-csv",type=Path)
    cli.add_argument("--unbound", action="store_true", help="从没有预登记共享绑定的方案开始")
    opts=cli.parse_args()
    if opts.append_csv:
        write_csv(opts.append_csv,opts.kind,append=True)
        print(f"追加合成资料：{opts.append_csv}")
    else:
        root=Path(__file__).resolve().parents[1]
        name=profile_name(opts.kind)
        result=seed(root/"profiles"/name,opts.kind,declare=not opts.unbound)
        print(f"数据 v{result['version']}，{result['rowCount']} 行。打开 ?profile={name}。")


if __name__=="__main__":
    main()
