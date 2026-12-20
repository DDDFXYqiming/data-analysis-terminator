#!/usr/bin/env python3
"""Seed only DAT's fixed synthetic index on loopback; prepare a separate append CSV."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from urllib.parse import urlsplit

from elasticsearch import Elasticsearch, helpers

INDEX = "dat-similar-sample-794"
PROFILE = "monthly_es_similar_sample"
FIELDS = ("rid", "period", "opened", "province", "grid", "theme", "content")
A, B = ("PRIVATE_SYNTHETIC_MARKER_123456" + end for end in ("abx", "aby"))
# With 1 difference out of 10, the short pair is exactly the 0.9 setting.
CASES = (
    ("2026-01", "北", "G01", "设备", "SECRETABCA"),
    ("2026-01", "北", "G01", "设备", "SECRETABCA"),
    ("2026-01", "北", "G01", "设备", "SECRETABCB"),
    ("2026-02", "北", "G01", "设备", "SECRETABCC"),
    ("2026-02", "北", "G02", "设备", A),
    ("2026-02", "北", "G02", "设备", B),
    ("2026-01", "南", "G01", "设备", "SECRETABCB"),
    ("2026-01", "北", "G01", "其他", "SECRETABCE"),
)
NEXT = (
    ("2026-03", "北", "G01", "设备", "SECRETABCD"),
    ("2026-03", "南", "G01", "设备", "SECRETABCC"),
)
MAPPING = {name: {"type": ("date" if name == "opened" else "text" if name == "content" else "keyword")}
           for name in FIELDS}


def records(append=False):
    for i, (period, province, grid, theme, content) in enumerate(CASES if not append else NEXT, 1 if not append else len(CASES) + 1):
        yield dict(zip(FIELDS, (f"synthetic-ticket-{i:02}", period, period + "-15T08:00:00Z",
                               province, grid, theme, content), strict=True))


def seed(es):
    if es.indices.exists(index=INDEX):
        raise ValueError(f"合成索引 {INDEX} 已存在，不覆盖")
    es.indices.create(index=INDEX, settings={"number_of_replicas": 0}, mappings={"properties": MAPPING})
    helpers.bulk(es, ({"_index": INDEX, "_id": row["rid"], "_source": row, "_op_type": "create"}
                      for row in records()), refresh=True)


def write_csv(path):
    with path.open("x", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(records(append=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--es-url", default="http://127.0.0.1:9200")
    parser.add_argument("--next-csv", type=Path)
    args = parser.parse_args()
    if args.next_csv:
        write_csv(args.next_csv)
        print(f"追加夹具已写入 {args.next_csv}")
        return
    url = urlsplit(args.es_url)
    if url.scheme not in ("http", "https") or url.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("只可在本机隔离 ES 创建固定合成索引")
    with Elasticsearch(args.es_url) as es:
        seed(es)
    print(f"合成索引就绪：{INDEX}，打开 ?profile={PROFILE}")


if __name__ == "__main__":
    main()
