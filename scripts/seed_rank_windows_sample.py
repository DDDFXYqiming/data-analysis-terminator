#!/usr/bin/env python3
"""Create isolated synthetic rank-window profile/data or an append batch."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from terminator.api.profiles_io import write_profile
from terminator.data import dataset

PROFILE = "rank_windows_sample"
TITLE = "同源榜单按排名区间编排（合成样例）"
SECTION = "榜单前后段核对"
FIRST, SECOND = "领先对象表", "其余对象表"
GAP, LIMITED = "并列空档验证", "已裁剪来源验证"
SHEET = "同源事实明细"
FILE = "rank_windows"
FIELDS = ("id", "period", "object_code", "object_name", "quantity")
BASE = [
    ("A001", "云杉", 7), ("A002", "松林", 6), ("A003", "松林", 6),
    ("A004", "榆树", 0), ("A005", "香樟", None),
]
NEXT = [("A004", "榆树", 12), ("A003", "松林", 4), ("A006", "石楠", 5)]


def fixture_parts():
    metric = {"id": "object_totals", "module": "aggregate",
              "dimensions": [{"key": k, "field": k} for k in ("object_code", "object_name")],
              "measures": [{"key": "value", "op": "sum", "field": "quantity", "precision": 0}],
              "sort": [{"key": "object_code", "order": "asc"}]}
    key, label, qty = (
        {"key": "object_code", "label": "对象键"}, {"key": "object_name", "label": "对象名称"},
        {"key": "value", "label": "累计量", "format": "int"},
    )

    def body(title, columns, source="object_totals"):
        return {"type": "table", "title": title, "rows": "items", "metric": source,
                "columns": columns, "limit": 1, "table_order": {"key": "value", "direction": "desc"}}

    def rank(start, stop):
        return {"start": start, "stop": stop, "ties": "competition", "identity": "object_code"}

    return dict(
        data={"engine": "duckdb", "adapter": "field_pool", "dataset_id": "ds_79010000000000000000000000000010",
              "month_field": "period", "required_fields": list(FIELDS),
              "field_types": {**dict.fromkeys(FIELDS, "keyword"), "quantity": "integer"},
              "identity_fields": ["id"], "no_empty_fields": ["id", "period", "object_code"]},
        metrics={"metrics": [metric, {**metric, "id": "limited_totals", "limit": 1}]},
        report={"title": TITLE, "heading_titles": "plain-v2",
                "chapters": [{"id": "c", "number": 1, "title": "累计对象", "sections": [
                    {"id": "s", "title": SECTION, "renderer": "table_section",
                     "metrics": ["object_totals","limited_totals"]}]}],
                "outputs": {kind: [{"key": kind, "filename": f"{FILE}.{ext}"}]
                            for kind, ext in (("markdown", "md"), ("docx", "docx"), ("html", "html"))}},
        render={"docx": {"numbering": {"enabled": True}}, "ledger_directory": True,
                "ledger_filename": FILE+".xlsx",
                "ledgers": {"all": {"metric": "object_totals", "sheets": [
                    {"sheet_name": SHEET, "rows": "items", "columns": [key, label, qty], "limit_unbounded": True}]}},
                "content_templates": {"sections": {"s": {"blocks": [
                    {**body(FIRST, [key, qty]), "verify_with_ledger": SHEET},
                    {**body(SECOND, [key, label, qty]), "verify_with_ledger": SHEET},
                    {**body(GAP, [key, qty]), "table_rank_window": rank(3, 3)},
                    {**body(LIMITED, [key, qty], "limited_totals"), "table_rank_window": rank(1, 1)},
                ]}}}},
    )


def write_csv(path: Path, next_period: bool = False):
    period = "2026-02" if next_period else "2026-01"
    with path.open("x", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(FIELDS)
        writer.writerows((f"{period}-{n}", period, key, name, value)
                         for n, (key, name, value) in enumerate(NEXT if next_period else BASE, 1))


def seed(profile: Path):
    profile.mkdir(parents=True, exist_ok=False)
    config = fixture_parts()
    write_profile(profile, config)
    with TemporaryDirectory(prefix="dat-ranks-790-") as tmp:
        file = Path(tmp) / "initial.csv"
        write_csv(file)
        return dataset.import_local(profile, config["data"], file, replace=False, expected=0)["dataset"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--next-csv", type=Path)
    opts = cli.parse_args()
    if opts.next_csv:
        write_csv(opts.next_csv, next_period=True)
        print(f"请在样例里追加导入 {opts.next_csv}")
    else:
        profile = Path(__file__).resolve().parents[1] / "profiles" / PROFILE
        result = seed(profile)
        print(f"数据 v{result['version']}，{result['rowCount']} 行。打开 ?profile={PROFILE}。")


if __name__ == "__main__":
    main()
