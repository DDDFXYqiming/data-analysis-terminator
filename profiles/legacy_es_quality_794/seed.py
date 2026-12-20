"""Seed only the fixed synthetic DAT 794 index on loopback; or write a March CSV."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from urllib.parse import urlsplit

from elasticsearch import Elasticsearch, helpers

INDEX = "dat-quality-sample-794"
PROFILE = "legacy_es_quality_794"
FIELDS = ("rid", "dispatch_day", "period", "region", "city", "county", "theme", "opened", "closed", "status",
          "matched", "timely", "solved", "score", "order_reference", "intake_body", "geo_admin", "geo_category", "geo_label", "geo_grid", "geo_grid_total", "candidate_text", "created_time", "flag_route", "flag_review")
MAPPING = {name: {"type": "date" if name == "dispatch_day" else "text" if name == "intake_body"
                   else "integer" if name == "geo_grid_total" else "boolean" if name.startswith("flag_") else "keyword"} for name in FIELDS}
PRE = (
    ("2026-01", "北", "D01", "设备", "20260108000000", "20260108000000.0", "completed", "true", "true", "true", "1"),
    ("2026-01", "北", "D01", "设备", "20260108010000", "20260109010000", "completed", "true", "false", "true", "4.5"),
    ("2026-01", "北", "D01", "设备", "20260108055959", "20260109060000.0", "completed", "false", "false", "false", "5"),
    ("2026-01", "南", "D01", "设备", "20260108060000", "20260108060000", "open", "false", "false", "false", "坏值"),
    ("2026-02", "北", "", "其他", "20260208120000", "20260208110000", "completed", "false", "false", "false", "0"),
    ("2026-02", "北", "D01", "设备", "20260208180000", "2026-02-09", "completed", "true", "true", "false", "4.5001"),
    ("2026-02", "南", "D01", "设备", "坏值", "20260208110000", "completed", "false", "false", "false", ""),
    ("2026-04", "北", "D01", "设备", "20260408080000", "20260408140000", "completed", "true", "true", "true", "3"),
)
NEXT = (
    ("2026-03", "北", "D01", "设备", "20260308060000", "20260309060001.0", "completed", "true", "false", "true", "4.5"),
    ("2026-03", "南", "D01", "设备", "20260308060000", "20260308060000", "completed", "false", "true", "true", "5"),
)


# These are strictly fictitious private-shaped values. The intake metric must not echo them.
INTAKE = (
    ("001", "synthetic-intake-text-A"), ("001", "synthetic-intake-text-A"),
    ("", "synthetic-intake-text-A "), ("001", "synthetic-intake-text-B"),
    ("0002", "synthetic-intake-text-A"), ("002", "synthetic-intake-text-C"),
    ("0002", "synthetic-intake-text-C"), ("004", "synthetic-intake-text-D"),
    ("0003", "synthetic-intake-text-C"), ("0003", "synthetic-intake-text-C"),
)


GEO = (
    ("001001", "设施", "设备", "001", 5), ("001104", "设施", "设备", "001", 5),
    ("004201", "其他", "通知", "001", 5), ("001999", "设施", "设备", "001", None),
    ("00", "其他", "通知", "", 9), ("001A00", "设施", "设备", "", 9),
    ("001Q00", "设施", "设备", "002", 0), ("", "设施", "设备", "003", 4),
    ("001002", "设施", "设备", "001", 4), ("001003", "设施", "设备", "001", None),
)


# Only authored synthetic business sentences; neither text nor input identifiers appear in candidate ledgers.
A = "合成设备异常需核对读数和最近替换时间"
B = "合成设备异常需核对读数和最近替换时刻"
CANDIDATES = (A, B, A, "短句", "通知", "检查", "确认网格", "独立巡检套件重新安装待复核", A, "短句")
FLAGS = ((True, False), (True, True), (False, True), (False, False), (False, False),
         (True, False), (False, True), (False, False), (True, True), (False, True))


def rows(append=False):
    for i, (period, region, county, theme, *tail) in enumerate(NEXT if append else PRE, len(PRE) + 1 if append else 1):
        yield dict(zip(FIELDS, (f"synthetic-{i:02}", period + "-08", period, region, "C01", county, theme, *tail, *INTAKE[i - 1], *GEO[i - 1], CANDIDATES[i - 1], f"{period}-08T00:{i:02d}:00", *FLAGS[i - 1]), strict=True))


def write_evidence_fixtures(out: Path):
    """Write only optional, authored synthetic evidence; never place it in a report or register it."""
    out.mkdir(parents=True, exist_ok=True)
    tables = {
        "categories.csv": (("period", "parent", "child", "definition", "aliases"), (
            ("2026-01", "设施", "设备", "例：设施下设备事项", "设施类设备"),
            ("2026-01", "其他", "设备", "例：其他下设备事项", "其他类设备"),
            ("2026-03", "设施", "设备", "例：仅适用三月设备事项", "三月设备"),
            ("2026-03", "其他", "设备", "例：未见本期事实", "未见事项"),
        )),
        "receipts.csv": (("period", "region", "ref", "state", "feedback", "reply"), (
            ("2026-02", "北", "R-02-N", "无反馈", "", ""),
            ("2026-02", "南", "R-02-S", "待回复", "合成受理，待查", ""),
            ("2026-03", "北", "R-03-N", "已收到", "仅供数据对照的合成记录", "已查看"),
        )),
    }
    for name, (header, data) in tables.items():
        with (out / name).open("x", encoding="utf-8-sig", newline="") as target:
            writer = csv.writer(target)
            writer.writerow(header)
            writer.writerows(data)


def seed(es):
    if es.indices.exists(index=INDEX):
        raise ValueError(f"{INDEX} 已存在；合成样例不替换任何索引")
    es.indices.create(index=INDEX, settings={"number_of_replicas": 0}, mappings={"properties": MAPPING})
    helpers.bulk(es, ({"_index": INDEX, "_id": row["rid"], "_source": row, "_op_type": "create"} for row in rows()), refresh=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--es-url", default="http://127.0.0.1:9200")
    change = parser.add_mutually_exclusive_group()
    change.add_argument("--next-csv", type=Path)
    change.add_argument("--evidence-dir", type=Path)
    args = parser.parse_args()
    if args.evidence_dir:
        write_evidence_fixtures(args.evidence_dir)
        return
    if args.next_csv:
        with args.next_csv.open("x", encoding="utf-8-sig", newline="") as target:
            writer = csv.DictWriter(target, FIELDS)
            writer.writeheader()
            writer.writerows(rows(append=True))
        return
    url = urlsplit(args.es_url)
    if url.scheme not in ("http", "https") or url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("只允许本机隔离测试 ES")
    with Elasticsearch(args.es_url) as es:
        seed(es)
    print(f"打开 ?profile={PROFILE} 查看合成数据")


if __name__ == "__main__":
    main()
