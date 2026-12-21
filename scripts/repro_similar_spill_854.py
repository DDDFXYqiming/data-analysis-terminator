"""Opt-in true-ES acceptance of the large synthetic #854 closed loop."""
from __future__ import annotations

import argparse
import importlib
import json
import math
import os
import random
import re
import resource
import tempfile
import time
from collections import defaultdict
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import httpx


def design(total_events, singleton_groups):
    """Seed a permutation of the declared multiset without retaining all inputs."""
    first_bulk = total_events * 6 // 10
    normal = "temperature-A"
    large = {("North", "skew-first"): (normal, "temperature-B", "temperature-C"),
             ("South", "skew-last"): ("temperature-X", "temperature-Y"),
             ("Small", f"site-{singleton_groups - 1:06d}"): (normal, "temperature-B")}
    n = total_events + singleton_groups + 4
    rng = random.Random(854)
    step = rng.randrange(1, n)
    while math.gcd(step, n) != 1:
        step += 1
    v = rng.randrange(n)

    def rows():
        nonlocal v
        for seq in range(n):
            if v < first_bulk:
                zone, cell, text = "North", "skew-first", normal
            elif v < total_events:
                zone, cell, text = "South", "skew-last", "temperature-X"
            elif v < total_events + singleton_groups:
                zone, cell, text = "Small", f"site-{v - total_events:06d}", normal
            else:
                zone, cell, text = (
                    ("North", "skew-first", "temperature-B"), ("North", "skew-first", "temperature-C"),
                    ("South", "skew-last", "temperature-Y"),
                    ("Small", f"site-{singleton_groups - 1:06d}", "temperature-B"),
                )[v-total_events-singleton_groups]
            v = (v + step) % n
            yield dict(zone=zone, cell=cell, kind="T", message=text, event=f"synthetic-id-{seq}", period="2026-02")

    return n, large, rows()


def independent(words):
    """Independent full matrix reference for the designed distinct short texts."""
    def distance(left, right):
        mat = [[i + j if not i or not j else 0 for j in range(len(right)+1)] for i in range(len(left)+1)]
        for i, a in enumerate(left, 1):
            for j, b in enumerate(right, 1):
                mat[i][j] = min(mat[i-1][j]+1, mat[i][j-1]+1, mat[i-1][j-1]+(a != b))
        return mat[-1][-1]

    texts = sorted(set(words))
    values = [1 - Fraction(distance(a, b), max(len(a), len(b))) for a, b in zip(texts, texts[1:])]
    flags = [v > Fraction(4, 5) for v in values]
    groups = sum(f and (not i or not flags[i-1]) for i, f in enumerate(flags))
    pairs = sum(flags)
    return groups, groups+pairs, pairs, pairs, max((float(v) for v, f in zip(values, flags) if f), default=None)


def seed(es, index, rows):
    columns = {k: {"type": "keyword"} for k in ("zone", "cell", "kind", "message", "event", "period")}
    settings = {"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1"}
    es.put(f"/{index}", json={"settings": settings, "mappings": {"dynamic": "strict", "properties": columns}}).raise_for_status()
    lines = []
    read = 0

    def flush():
        response = es.post(f"/{index}/_bulk", params={"filter_path": "errors"},
                           content=("\n".join(lines) + "\n").encode(),
                           headers={"Content-Type": "application/x-ndjson"}).raise_for_status()
        if response.json().get("errors") is not False:
            raise RuntimeError("Synthetic bulk write did not fully succeed")
        lines.clear()

    for row in rows:
        lines.extend(('{"index":{}}', json.dumps(row, separators=(",", ":"))))
        read += 1
        if len(lines) == 16_000:
            flush()
            if read % 200_000 == 0:
                print(f"Seeded {read:,} synthetic events", flush=True)
    if lines:
        flush()
    es.post(f"/{index}/_refresh").raise_for_status()
    assert es.get(f"/{index}/_count").raise_for_status().json()["count"] == read


def acceptance(private, endpoint, index, total, special, partition_count, disconnect, keep):
    from fastapi.testclient import TestClient
    from openpyxl import load_workbook

    from terminator.analysis.metrics.standalone import similar_review as sim
    from terminator.api.profiles_io import write_profile
    from terminator.config.profile import read_profile
    from terminator.data.revisions import storage

    os.environ.update(ES_URL=endpoint, ES_INDEX=index, ES_PROFILE_BIND_INDEX=index, ES_USERNAME="", ES_USER="", ES_PASSWORD="",
                      LLM_BASE_URL="", LLM_API_KEY="", ENABLE_SCHEDULE="false",
                      DAT_SIMILAR_MAX_SCAN_ROWS=str(total+50), DAT_SIMILAR_MAX_DISTINCT_TEXTS="150000",
                      DAT_SIMILAR_MAX_SPOOL_MIB="128")
    api = importlib.import_module("terminator.api.app")
    profile = private / "profiles" / "synthetic_spill_854_es"
    profile.mkdir(parents=True)
    api.PROFILES_DIR = profile.parent
    api.REPO_ROOT = private
    api._jobs = {}
    data = {"engine": "elasticsearch", "es_index": index, "adapter": "field_pool", "connected_read_only": True,
            "field_types": dict.fromkeys(("zone", "cell", "kind", "message", "event", "period"), "keyword")}
    metric = {"module": "duplicate_groups", "id": "audit", "scope": "default",
              "province_field": "zone", "grid_field": "cell", "theme_field": "kind", "content_field": "message",
              "record_field": "event", "duplicate_window": "per_month", "duplicate_month_field": "period",
              "similarity_threshold": .8, sim.MIN_LENGTH: 10, sim.MAX_LENGTH: 32, sim.METHOD: sim.ADJACENT,
              sim.SUMMARY: True, sim.BUDGETED: True, sim.SPILL: True, sim.ONLY: True,
              sim.MEMORY: 64, sim.WORK: 50_000_000, sim.PARTITION_LIMIT: 6, "top_size": 1}
    cols = (*sim.SUMMARY_KEYS, *sim.SUMMARY_COUNTS, "max_similarity")
    receipt = ("status", "observed", "compared", "exact_copies", "partitions_total", "partitions_completed",
               "partition_returned", "partition_not_returned", "work_units", "spool_disk_bytes", "spool_cache_bytes")
    def table(title, rowset, keys, *, full=True):
        return {"sheet_name": title, "rows": rowset, "strict_row_source": True, **({"limit_unbounded": True} if full else {}),
                "columns": [{"key": k, "label": k} for k in keys]}
    render = {"ledger_filename": "covered.xlsx", "ledgers": {"audit": {"metric": "audit", "sheets": [
        table("Summary", "similar_review_summary", receipt),
        table("Rollup", "similar_dimension_rows", cols),
        table("Details", "similar_partition_rows", (*sim.GROUP, "status", *sim.SUMMARY_COUNTS, "max_similarity"), full=False),
    ]}}}
    report = {"title": "Synthetic temperature audit", "chapters": [{"id": "audit", "title": "Audit", "sections": [
        {"id": "verify", "title": "Coverage", "renderer": "table_section", "metrics": ["audit"]},
    ]}], "outputs": {"markdown": [{"key": "md", "filename": "audit.md"}]}}
    write_profile(profile, {"data": data, "report": report, "metrics": {"metrics": []}, "render": render})
    exp = {key: independent(words) for key, words in special.items()}
    fallback = (0, 0, 0, 0, None)
    rollups = defaultdict(list)
    for (province, _), value in exp.items():
        rollups[province].append(value)
    rollups = {name: tuple(sum(value[i] for value in rows) for i in range(4)) +
               (max(v[4] for v in rows if v[4] is not None),) for name, rows in rollups.items()}

    count = 0
    original = sim.Review._spilled_partition
    original_finish = sim.Review.finish
    def independent_readback(review, key, cap):
        nonlocal count
        result, samples, seen = original(review, key, cap)
        want = exp.get(key[:2], fallback)
        assert tuple(result[k] for k in (*sim.SUMMARY_COUNTS, "max_similarity")) == want
        count += 1
        return result, samples, seen

    def check_coverage(review, *args):
        result = original_finish(review, *args)
        assert result["rowset_coverage"] == {"similar_partition_rows": "limited", "similar_dimension_rows": "complete"}
        return result

    try:
        sim.Review._spilled_partition = independent_readback
        sim.Review.finish = check_coverage
        with TestClient(api.create_app()) as client:
            saved = client.post(f"/api/profiles/{profile.name}/metrics",
                                json={"id":"audit", "module":"duplicate_groups", "params":{k:v for k,v in metric.items()
                                                                                           if k not in {"id","module"}}})
            assert saved.status_code == 201, saved.text
            reopened = read_profile(str(profile))["metrics"]["metrics"][0]
            assert all(reopened.get(k) == v for k, v in metric.items())
            assert client.get(f"/api/profiles/{profile.name}/metric-check").raise_for_status().json()["status"] == "passed"
            assert not list((storage(profile)/"similar-scratch").glob("terminator-*"))
            requested = os.environ["DAT_SIMILAR_MAX_SCAN_ROWS"]
            os.environ["DAT_SIMILAR_MAX_SCAN_ROWS"] = "1000"
            refused = client.post("/api/metrics/preview", json={"profile": profile.name, "metric": reopened})
            assert (refused.status_code == 400 and "来源已确认" in refused.text and f"{total:,}" in refused.text
                    and "DAT_SIMILAR_MAX_SCAN_ROWS" in refused.text and count == 0), refused.text
            assert not list((storage(profile)/"similar-scratch").glob("terminator-*"))
            os.environ["DAT_SIMILAR_MAX_SCAN_ROWS"] = requested
            started = time.monotonic()
            job = client.post("/api/reports/run", json={"profile": profile.name}).raise_for_status().json()["jobId"]
            deadline = started + 600
            while time.monotonic() < deadline:
                done = client.get("/api/reports/jobs/"+job).raise_for_status().json()
                if done["status"] not in {"queued", "running"}:
                    break
                time.sleep(1)
            assert done["status"] == "done", done
            [download] = [f for f in done["outputs"] if f["name"].endswith(".xlsx")]
            name = download["name"]
            manifest_path = Path(download["path"]).parent.parent / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            assert manifest["mock"] is False and manifest["engine"] == "elasticsearch"
            scopes = {row["table"]: row for row in done["findingReview"]["ledgerScopes"]}
            assert scopes["Details"]["upstream"] == "limited" and scopes["Details"]["written"] == 6
            assert scopes["Rollup"]["upstream"] != "limited" and scopes["Rollup"]["written"] == 3
            binary = client.get(f"/api/reports/jobs/{job}/files/{quote(name)}").raise_for_status().content
            seconds = time.monotonic() - started
            if keep:
                (keep / f"similar-854-{job}.xlsx").write_bytes(binary)
            book = load_workbook(BytesIO(binary), read_only=True, data_only=True)
            try:
                assert count == partition_count
                rollup_rows = {r[0]: r[3:] for r in list(book["Rollup"].values)[1:]}
                assert set(rollup_rows) == set(rollups), rollup_rows
                for zone, row in rollup_rows.items():
                    assert row[:4] == rollups[zone][:4] and math.isclose(row[4], rollups[zone][4], abs_tol=1e-14)
                facts = list(book["Summary"].values)[1]
                assert facts[:8] == ("ok", total, partition_count+4, total-partition_count-4,
                                     partition_count, partition_count, 6, partition_count-6), facts
                assert len(list(book["Details"].values)) == 7
                cells = str([list(s.values) for s in book.worksheets])
                assert not any(text in cells for text in ("temperature-", "skew-first", "site-", "synthetic-id-"))
            finally:
                book.close()
            assert not list((storage(profile)/"similar-scratch").glob("terminator-*"))
            evidence = {"job": job, "elapsed_seconds": round(seconds, 3),
                        "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                        "partitions_checked": count, "xlsx": dict(zip(receipt, facts, strict=True)),
                        "rollups": rollup_rows, "early_budget_refused": True, "temporary_cleanup": True}
            print(json.dumps(evidence, ensure_ascii=False), flush=True)

            def listings():
                return [client.get(url, params={"profile": profile.name}).raise_for_status().json()
                        for url in ("/api/reports/jobs", "/api/reports/history")]

            before = listings()
            disconnect()
            refused = client.post("/api/reports/run", json={"profile": profile.name})
            assert refused.status_code == 403 and "已连接索引不可读" in refused.text, refused.text
            assert listings() == before
            print("Source-loss formal request: 403; no new report job, history or artifact", flush=True)
    finally:
        sim.Review._spilled_partition = original
        sim.Review.finish = original_finish


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True, help="专用 loopback 测试 ES 的 HTTP 端口")
    parser.add_argument("--cluster", required=True, help="唯一专用测试集群名 dat-854-…，必须在写合成数据前一致")
    parser.add_argument("--keep-workbook", action="store_true", help="将已下载的合成工作簿副本保留在专用目录")
    parser.add_argument("--smoke", action="store_true", help="只用 30 个小分区检查环境/返回契约")
    parser.add_argument("--scratch", type=Path, required=True, help="专用目录，仅当前运行创建隔离 Profile 和输出")
    args = parser.parse_args()
    if not 1024 < args.port < 65536 or not re.fullmatch(r"dat-854-[a-z0-9-]{6,48}", args.cluster):
        parser.error("需要专用测试端口和 dat-854- 开头的测试集群名")
    endpoint = f"http://127.0.0.1:{args.port}"
    total_events, singleton = (2000, 30) if args.smoke else (2_000_000, 100_000)
    total, special, rows = design(total_events, singleton)
    index = "synthetic-854-" + uuid4().hex
    with httpx.Client(base_url=endpoint, timeout=120, trust_env=False) as es:
        info = es.get("/").raise_for_status().json()
        if info.get("cluster_name") != args.cluster or not info.get("cluster_uuid") or info["cluster_uuid"] == "_na_":
            raise RuntimeError("Loopback cluster identity is not the requested dedicated test cluster")
        try:
            began = time.monotonic()
            seed(es, index, rows)
            print(f"ES {info['version']['number']}: seeded {total:,} synthetic events in {time.monotonic()-began:.3f}s", flush=True)
            with tempfile.TemporaryDirectory(prefix="similar-854-", dir=args.scratch) as root:
                acceptance(Path(root), endpoint, index, total, special, singleton+2,
                           lambda: es.delete(f"/{index}").raise_for_status(), args.scratch if args.keep_workbook else None)
        finally:
            # Only this run's freshly generated index can be removed.
            deleted = es.delete(f"/{index}")
            if deleted.status_code != 404:
                deleted.raise_for_status()


if __name__ == "__main__":
    main()
