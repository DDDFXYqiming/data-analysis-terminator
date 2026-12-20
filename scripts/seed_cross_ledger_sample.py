#!/usr/bin/env python3
"""Install the synthetic #790 fixture into a dedicated loopback Elasticsearch."""
from __future__ import annotations

import argparse
from pathlib import Path
from urllib.parse import urlsplit

from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk

from terminator.api.profiles_io import write_profile


PROFILE = "cross_790_sample"
INDEX = "dat-790-cross-fixture"
FIRST = "时段交叉表"
SECOND = "主题交叉表"
FIRST_SHEET = "O'Brien 交叉数据"
SECOND_SHEET = "主题交叉数据"
ORDINARY = "普通核对表"
INTRO_SECTION = "后文对照小节"
TITLE = "交叉表与台账分流（合成验收）"
DOC_ID = "cross_ledger"
FIELDS = {"period": "keyword", "day": "date", "slot": "keyword", "theme": "keyword", "kind": "keyword"}
ES_ROWS = [
    ("2026-01", "2026-01-06", "01", "话题 A", "001"),
    ("2026-01", "2026-01-06", "01", "话题 A", "001"),
    ("2026-01", "2026-01-06", "01", "话题 B", "002"),
    ("2026-01", "2026-01-06", "02", "话题 A", "001"),
    ("2026-02", "2026-02-06", "02", "话题 C", "003"),
    ("2026-02", "2026-02-06", "02", "话题 C", "003"),
    ("2026-02", "2026-02-06", "03", "话题 D", "004"),
]


def fixture_parts():
    blocks = [{"type": "pairs_long", "title": FIRST, "metric": "first", "sub_name": "kind_counts",
               "outer_label": "时段", "sub_label": "类别", "outer_limit": 1, "inner_limit": 1, "limit": 1},
              {"type": "pairs_long", "title": SECOND, "metric": "second", "sub_name": "slot_counts",
               "outer_label": "主题", "sub_label": "时段", "limit": 1},
              {"type": "table", "title": ORDINARY, "metric": "first", "rows": "items",
               "columns": [{"key": "key", "label": "对照时段"}, {"key": "count", "label": "计数"}]},
              {"type": "chart", "title": "保留图", "metric": "first", "chart_type": "bar",
               "rows": "items", "label": "key", "value": "count"}]
    metrics = [
        {"id": "first", "module": "terms_nested", "field": "slot", "size": 2, "sub_agg_name": "kind_counts",
         "sub_agg": {"type": "terms", "field": "kind", "size": 10}},
        {"id": "second", "module": "terms_nested", "field": "theme", "size": 10, "sub_agg_name": "slot_counts",
         "sub_agg": {"type": "terms", "field": "slot", "size": 10}},
    ]
    return {
        "data": {"adapter": "field_pool", "es_index": INDEX, "date_field": "day", "month_field": "period",
                 "field_types": FIELDS, "required_fields": list(FIELDS)},
        "metrics": {"metrics": metrics},
        "report": {
            "title": TITLE, "heading_titles": "plain-v1",
            "chapters": [{"id": "one", "title": "交叉结果", "sections": [
                {"id": "cross", "title": "实际交叉小节", "renderer": "table_section", "metrics": ["first", "second"]},
                {"id": "intro", "title": INTRO_SECTION, "renderer": "table_section", "metrics": []},
            ]}],
            "outputs": {ext: [{"key": kind, "filename": f"{DOC_ID}.{suffix}"}]
                        for ext, kind, suffix in (("markdown","md","md"), ("html","html","html"), ("docx","docx","docx"))},
        },
        "render": {"docx": {"numbering": {"enabled": True, "by_chapter": True}},
                   "ledger_directory": True, "ledger_filename": DOC_ID + ".xlsx",
                   "content_templates": {"sections": {"cross": {"blocks": blocks}, "intro": {"blocks": [
                       {"type": "text", "text": "后文章节从{table_no:" + FIRST + "}读得排序。"},
                       {"type": "text", "text": "既有无关引用：{table_no:早先不存在的表}。"},
                   ]}}},
        },
    }


def seed(url: str, profile_dir: Path):
    address = urlsplit(url)
    if (address.scheme != "http" or address.hostname not in {"localhost", "127.0.0.1", "::1"}
            or address.username or address.password or address.path not in ("", "/") or address.query or address.fragment):
        raise ValueError("样例只允许连接本机的专用 HTTP Elasticsearch")
    if profile_dir.exists():
        raise ValueError(f"不覆盖已有方案：{profile_dir}")
    with Elasticsearch(url) as es:
        if es.info()["cluster_name"] != "dat-f-long-cross-790":
            raise ValueError("请只使用名为 dat-f-long-cross-790 的临时验收集群")
        es.indices.create(index=INDEX, settings={"number_of_replicas": 0},
                          mappings={"properties": {key: {"type": kind} for key, kind in FIELDS.items()}})
        bulk(es, [{"_index": INDEX, "_id": str(n), "_source": dict(zip(FIELDS, row, strict=True))}
                  for n, row in enumerate(ES_ROWS)], refresh=True)
    profile_dir.mkdir(parents=True, exist_ok=False)
    write_profile(profile_dir, fixture_parts())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--es-url", default="http://127.0.0.1:9232")
    args = parser.parse_args()
    profile_dir = Path(__file__).resolve().parents[1] / "profiles" / PROFILE
    seed(args.es_url, profile_dir)
    print(f"已写入独立全合成方案。打开 ?profile={PROFILE}，真实取数后可编辑。")


if __name__ == "__main__":
    main()
