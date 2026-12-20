#!/usr/bin/env python3
"""Seed only the fixed local synthetic ES text index, or write an append file."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from urllib.parse import urlsplit

from elasticsearch import Elasticsearch, helpers

INDEX = "dat-text-review-794"
PROFILE = "legacy_es_text_794"
FIELDS = ("rid", "opened", "period", "region", "family", "detail_class", "label", "body")
MAPPING = {name: {"type": "date" if name == "opened" else "text" if name == "body" else "keyword"}
           for name in FIELDS}
BASE = (
    ("2026-01", "北", "A", "A01", "设备", "  哈哈哈哈  "),
    ("2026-01", "北", "A", "A01", "设备", "哈哈哈哈"),
    ("2026-01", "北", "A", "A01", "设备", "哈哈哈哈哈"),
    ("2026-01", "北", "A", "A01", "设备", "SYNTHETIC_PRIVATE_TOPIC_LONG_哈哈"),
    ("2026-01", "北", "B", "B01", "设备", "完全不匹配"),
    ("2026-01", "林样例", "A", "A01", "32147", "哈哈"),
    ("2026-02", "北", "A", "A01", "设备", ""),
    ("2026-02", "南", "A", "A01", "设备", 91234567890),
)
NEXT = (
    ("2026-03", "北", "A", "A01", "设备", "哈哈哈哈"),
    ("2026-03", "南", "A", "A01", "信息不足", ""),
)


def rows(append=False):
    first, data = (len(BASE) + 1, NEXT) if append else (1, BASE)
    for i, (month, region, family, detail_class, label, body) in enumerate(data, first):
        yield dict(zip(FIELDS, (f"synthetic-private-{i:02}", month + "-15T08:00:00Z", month,
                               region, family, detail_class, label, body), strict=True))


def seed(es):
    if es.indices.exists(index=INDEX):
        raise ValueError(f"已存在 {INDEX}，不覆盖数据")
    es.indices.create(index=INDEX, settings={"number_of_replicas": 0}, mappings={"properties": MAPPING})
    helpers.bulk(es, ({"_index": INDEX, "_id": row["rid"], "_source": row, "_op_type": "create"}
                      for row in rows()), refresh=True)


def write_csv(path):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        writer.writerows(rows(append=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--es-url", default="http://127.0.0.1:9200")
    parser.add_argument("--next-csv", type=Path)
    args = parser.parse_args()
    if args.next_csv:
        write_csv(args.next_csv)
        return
    url = urlsplit(args.es_url)
    if url.scheme not in ("http", "https") or url.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("只可使用本机隔离合成 ES")
    with Elasticsearch(args.es_url) as es:
        if es.info().get("cluster_name") != "dat-synthetic-794":
            raise ValueError("集群不是专用合成验收集群 dat-synthetic-794，未执行写入")
        seed(es)
    print(f"合成索引就绪：打开 ?profile={PROFILE}")


if __name__ == "__main__":
    main()
