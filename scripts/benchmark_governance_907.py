"""Public synthetic #907 acceptance against a named, isolated loopback ES."""
from __future__ import annotations

import argparse
from contextlib import closing
from collections import Counter
import importlib
import json
import os
from pathlib import Path
import resource
from time import monotonic, sleep
from io import BytesIO
from urllib.parse import quote
from uuid import uuid4
from urllib.parse import urlsplit

import httpx
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.api.profiles_io import write_profile
from terminator.analysis.portable.elasticsearch import ElasticAnalysis
from terminator.config.settings import get_settings
from tests.test_action_breakdown_907 import FIELDS, NAME, ROWS, recipe
from tests.test_text_import_876 import confirm

CLUSTER = "dat-b-907-only"
INDEX = "synthetic_actions_907"
PROPERTIES = {key: {"type": {"integer": "long"}.get(value, value)} for key, value in FIELDS.items()}


def rows(total):
    for i in range(total):
        _, month, tag, note = ROWS[i % 7]
        yield (i+1, month, tag, note)


def load(connection, total):
    sort = [key for key in sorted(FIELDS) if key not in {"day", "business"}]
    settings = {"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1",
                "index.sort.field": sort, "index.sort.order": ["asc"]*len(sort)}
    connection.put(f"/{INDEX}", json={
        "mappings": {"dynamic": "strict", "properties": PROPERTIES}, "settings": settings,
    }).raise_for_status()
    payload = []
    started = monotonic()
    def flush():
        if not payload:
            return
        sent = connection.post(f"/{INDEX}/_bulk", params={"filter_path": "errors,items.*.error"},
                               content=("\n".join(payload)+"\n").encode(),
                               headers={"Content-Type": "application/x-ndjson"}).raise_for_status().json()
        assert sent.get("errors") is False, sent
        payload.clear()

    def add(serial, month, tag, note, station="甲站"):
        data = {"serial": serial, "day": f"2026-{month}-01", "period": month, "tag": tag, "note": note,
                "station": station, "device": "设备1", "business": "相同业务号"}
        payload.extend(('{"index":{}}', json.dumps(data, ensure_ascii=False, separators=(",", ":"))))
        if len(payload) >= 24_000:
            flush()

    for serial, month, tag, note in rows(total):
        add(serial, month, tag, note)
    add(total+1, "01", "Gold", "未授权对照", station="非授权站")
    flush()
    connection.post(f"/{INDEX}/_refresh").raise_for_status()
    assert connection.get(f"/{INDEX}/_count").raise_for_status().json()["count"] == total + 1
    print(f"loaded={total+1}, seconds={monotonic()-started:.2f}", flush=True)


def oracle(total):
    by_whole, by_month, bucket, independent = Counter(), Counter(), Counter(), Counter()
    cycles, tail = divmod(total, len(ROWS))
    overlap = 0
    for j, (_, period, tag, note) in enumerate(ROWS):
        count = cycles + (j < tail)
        primary = "校准" in note
        set_match = tag in {"Blue", "Gold"}
        independent["calibrate"] += count if primary else 0
        independent["colors"] += count if set_match else 0
        overlap += count if primary and set_match else 0
        key = "calibrate" if primary else "colors" if set_match else "_other"
        bucket[key] += count
        by_whole[key, note] += count
        by_month[key, note, period] += count
    independent["_other"] = bucket["_other"]
    def breakdown(values, key):
        repeated = [n for code, n in values.items() if code[0] == key and n > 1]
        return len(repeated), sum(repeated), sum(n-1 for n in repeated)
    result = {}
    for key in bucket:
        whole = breakdown(by_whole, key)
        window = breakdown(by_month, key)
        result[key] = (independent[key], bucket[key], total, *whole, *window,
                       None if key == "_other" else whole[2]*.5, None)
    return result, (total, overlap, bucket["_other"], 0, "unique", "first", "未接入")


def formal(client, profile_url, archive):
    assert client.get(profile_url+"/metric-check").raise_for_status().json()["status"] == "passed"
    revision = client.get(profile_url).raise_for_status().json()["revision"]
    started = monotonic()
    receipt = confirm(client, {"kind": "generate", "profile": NAME, "requestId": uuid4().hex, "revision": revision})
    job = receipt["result"]["jobId"]
    endpoint = f"/api/reports/jobs/{job}"
    while True:
        status = client.get(endpoint).raise_for_status().json()
        if status["status"] not in ("queued", "running", "cancelling"):
            break
        # The acceptance client must outlive the explicit 300-second product
        # budget so it can capture the same job's first cause or both downloads.
        if monotonic() - started > 330:
            raise RuntimeError(f"Job {job} did not settle; inspect its existing result")
        sleep(0.5)
    assert status["status"] == "done", status.get("error") or status
    archive.mkdir()
    buffers = {}
    for item in status["outputs"]:
        name = item["name"]
        extension = Path(name).suffix
        if extension in (".docx", ".xlsx"):
            content = client.get(endpoint + f"/files/{quote(name)}").raise_for_status().content
            buffers[extension] = content
            (archive/("formal"+extension)).write_bytes(content)
    print(f"Formal job {job}: Word and Excel downloaded", flush=True)
    return load_workbook(BytesIO(buffers[".xlsx"])), Document(BytesIO(buffers[".docx"]))


def evaluate(endpoint, work, total):
    os.environ.update(ENABLE_SCHEDULE="false", ES_URL=endpoint, ES_USER="", ES_PASSWORD="",
                      LLM_BASE_URL="", LLM_API_KEY="")
    get_settings.cache_clear()
    app = importlib.import_module("terminator.api.app")
    app.REPO_ROOT = work
    app.PROFILES_DIR = work/"profiles"
    target = app.PROFILES_DIR/NAME
    target.mkdir(parents=True)
    cfg = recipe()
    cfg["metrics"]["metrics"] = cfg["metrics"]["metrics"][:1]  # one source execution, no preview fetch
    del cfg["render"]["ledgers"]["delta"]
    cfg["data"].update(engine="elasticsearch", es_index=INDEX, row_filters=[
        {"field": "station", "op": "eq", "value": "甲站"},
    ])
    write_profile(target, cfg)
    original = ElasticAnalysis._search
    stats = Counter()
    def tracked(self, query, aggs):
        stats["calls"] += 1
        stats["composite" if "groups" in aggs else "mapping_total"] += 1
        pits.add(id(self.snapshot))
        n, data = original(self, query, aggs)
        if "groups" in data:
            stats["buckets"] += len(data["groups"]["buckets"])
            if stats["composite"] % 64 == 0:
                print(f"pages={stats['composite']} buckets={stats['buckets']}", flush=True)
        return n, data
    pits = set()
    ElasticAnalysis._search = tracked
    started = monotonic()
    try:
        with TestClient(app.create_app()) as client:
            book, doc = formal(client, f"/api/profiles/{NAME}", work/"delivered")
        # The formal small-fixture control adds a derived sheet, which is not
        # needed to prove the single analysis here. Check both downloads with
        # the independent small-period oracle below.
        from tests.test_action_breakdown_907 import TITLE, SUMMARY, word_table
        expected, summary = oracle(total)
        with closing(book):
            assert {r[0]: r[1:] for r in list(book[TITLE].values)[1:]} == expected
            assert list(book[SUMMARY].values)[1] == summary
        body = word_table(doc, "全期重复组")
        for key in ("calibrate", "colors"):
            assert any(r[0] == key and tuple(int(v.replace(",", "")) for v in r[1:10]) == expected[key][:9]
                       for r in body)
        assert len(pits) == 1 and stats["mapping_total"] == 1 and stats["buckets"] == total
        print(json.dumps({"stats": dict(stats), "pits": len(pits), "reported": summary, "expected": expected,
                          "seconds": monotonic()-started, "python_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},
                         ensure_ascii=False), flush=True)
    finally:
        ElasticAnalysis._search = original


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--endpoint", default="http://127.0.0.1:27984")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--rows", type=int, default=1_048_576)
    args = ap.parse_args()
    url = urlsplit(args.endpoint)
    if (url.scheme, url.hostname, url.port, url.path) != ("http", "127.0.0.1", 27984, "") or not 7 <= args.rows <= 1_100_000:
        ap.error("Only the dedicated loopback test service and a bounded synthetic input are supported")
    args.work.mkdir(parents=True, exist_ok=False)
    with httpx.Client(base_url=args.endpoint, timeout=60, trust_env=False) as es:
        assert es.get("/").raise_for_status().json()["cluster_name"] == CLUSTER
        assert not es.head(f"/{INDEX}").is_success, "Use a fresh isolated index"
        load(es, args.rows)
    evaluate(args.endpoint, args.work, args.rows)
