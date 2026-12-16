from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from elasticsearch import ConnectionError as ESConnectionError

from terminator.config.settings import Settings
from terminator.data.es_client import create_es_client


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label-field", required=True)
    parser.add_argument("--label", action="append", required=True)
    parser.add_argument("--field", action="append", required=True)
    args = parser.parse_args()
    settings = Settings()
    try:
        es = create_es_client(settings)
        info = es.info()
    except ESConnectionError as e:
        print(f"无法连接到 Elasticsearch ({settings.es_url}): {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"ES 连接异常: {e}", file=sys.stderr)
        sys.exit(1)

    index = settings.es_index
    cluster_name = info.get("cluster_name", "unknown")
    print(f"已连接到 ES: {settings.es_url} (cluster: {cluster_name}, index: {index})")

    total_all = es.count(index=index, query={"match_all": {}})
    print(f"索引 {index} 总文档数: {total_all.get('count', 0)}\n")

    for label in args.label:
        print(f"===== 标签: {label} =====")

        total_resp = es.count(
            index=index,
            query={"term": {args.label_field: label}},
        )
        total = total_resp.get("count", 0)
        print(f"总文档数: {total}")

        if total == 0:
            print()
            continue

        for field in args.field:
            missing_resp = es.count(
                index=index,
                query={
                    "bool": {
                        "must": {"term": {args.label_field: label}},
                        "must_not": {"exists": {"field": field}},
                    }
                },
            )
            missing = missing_resp.get("count", 0)

            empty_resp = es.count(
                index=index,
                query={
                    "bool": {
                        "must": [
                            {"term": {args.label_field: label}},
                            {"exists": {"field": field}},
                            {"term": {f"{field}.keyword": ""}},
                        ]
                    }
                },
            )
            empty = empty_resp.get("count", 0)

            print(f"  {field}: 不存在/空值={missing}, 显式空字符串={empty}, 合计异常={missing + empty}")

        search_resp = es.search(
            index=index,
            query={"term": {args.label_field: label}},
            size=5,
            _source=args.field,
        )
        hits = search_resp.get("hits", {}).get("hits", [])
        print(f"\n  前 {len(hits)} 条样本:")
        for i, hit in enumerate(hits, 1):
            src = hit.get("_source", {})
            vals = {f: repr(src.get(f, "<缺失>")) for f in args.field}
            print(f"    [{i}] {vals}")
        print()

    print("检查完成。")


if __name__ == "__main__":
    main()

