"""Public synthetic Linux acceptance for #906, on DuckDB or an isolated loopback ES."""
from __future__ import annotations

import argparse
import csv
import importlib
import json
import math
from io import BytesIO
import os
from pathlib import Path
import re
import resource
import tempfile
import time
from urllib.parse import quote
from uuid import uuid4

import duckdb
import httpx

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profiles" / "device_member_words_886"
FIELDS = ("record_id", "site", "device", "period", "day", "fault_tag", "remarks")
WORDS = ("温度", "温温", "温度高")


def fixture(directory, total):
    """Order opposing halves around the logical page boundary, with a single huge repeated group."""
    january = min(1_000_000, total // 2)
    pairs = min(131_072, total // 8)
    def payload(seq, site, device, month, tag, body):
        return (str(seq), site, device, month, month+"-02", tag, body)

    def text(i):
        if i % 251 == 0:
            return "长"*180 + "温度低"
        return ("温度高温度高", "温温温", "正常", "温度低")[i % 4]

    index = 0
    out = []
    for month, amount, second in (("2026-01", january, False), ("2026-02", total-january, True)):
        file = directory / (month + ".csv")
        out.append(file)
        with file.open("w", encoding="utf-8", newline="") as fp:
            writer = csv.writer(fp)
            writer.writerow(FIELDS)
            sequence = reversed(range(pairs)) if second else range(pairs)
            for i in sequence:
                writer.writerow(payload(index, "A", str(i), month, "提示" if second else "热", text(i)))
                index += 1
            if second:
                writer.writerow(payload(index, "B", "0", month, "热", text(0)))
                index += 1
            for _ in range(amount - pairs - int(second)):
                writer.writerow(payload(index, "A", "large", month, "电", "温度正常"))
                index += 1
    assert index == total
    return out, january


def oracle(files, private):
    """Independent DuckDB SQL GROUP BY, JOIN and position-based word counting."""
    db = duckdb.connect()
    try:
        db.execute("SET threads=2")
        db.execute("SET memory_limit='512MB'")
        db.execute("SET temp_directory=?", [str(private/"oracle-scratch")])
        db.execute("CREATE TABLE facts AS SELECT * FROM read_csv(?, auto_detect=true, all_varchar=true)",
                   [[str(p) for p in files]])
        outputs = []
        for month in (None, "2026-01"):
            sql = """
                WITH src AS (
                    SELECT site, device, fault_tag, remarks FROM facts WHERE (? IS NULL OR period=?)
                ), qualified AS (
                    SELECT site, device, remarks FROM src GROUP BY ALL HAVING count(*)>=2
                ), grouped AS (
                    SELECT 'all' AS record_scope, site, fault_tag, remarks, count(*) AS n
                    FROM src GROUP BY ALL
                    UNION ALL
                    SELECT 'exact_members', src.site, src.fault_tag, src.remarks, count(*)
                    FROM src JOIN qualified USING(site,device,remarks) GROUP BY ALL
                ), vocab(slot,word) AS (VALUES (1,?),(2,?),(3,?)),
                eval AS (
                    SELECT remarks, slot, len(list_filter(range(1, length(remarks)+1),
                        x -> substr(remarks,x,length(word))=word)) AS hits
                    FROM (SELECT DISTINCT remarks FROM grouped), vocab
                )
                SELECT record_scope, site, fault_tag, slot, sum(n), sum(n),
                       sum(CASE WHEN hits>0 THEN n ELSE 0 END), sum(n*hits)
                FROM grouped JOIN eval USING(remarks) GROUP BY ALL
            """
            result = {}
            for scope, site, tag, slot, sample, denom, hits, times in db.execute(sql, [month, month, *WORDS]).fetchall():
                result[scope, site, tag, slot] = sample, denom, hits, times, hits/denom*100
            for scope, site, tag, slot in tuple(result):
                if scope == "all":
                    result.setdefault(("exact_members",site,tag,slot), (0,0,0,0,None))
            outputs.append(result)
        return outputs
    finally:
        db.close()


def initialize_es(es, index, files):
    mapping = {key: {"type": "date" if key == "day" else "keyword"} for key in FIELDS}
    es.put(f"/{index}", json={"settings": {"number_of_shards":1,"number_of_replicas":0,"refresh_interval":"-1"},
                              "mappings": {"dynamic":"strict","properties":mapping}}).raise_for_status()
    rows = []
    received = 0
    def batch():
        reply = es.post(f"/{index}/_bulk", params={"filter_path":"errors"}, content=("\n".join(rows)+"\n").encode(),
                        headers={"Content-Type":"application/x-ndjson"}).raise_for_status()
        assert reply.json().get("errors") is False
        rows.clear()
    for file in files:
        with file.open(encoding="utf-8", newline="") as fp:
            for row in csv.DictReader(fp):
                rows.extend(('{"index":{}}',json.dumps(row,ensure_ascii=False,separators=(",",":"))))
                received += 1
                if len(rows) == 16_000:
                    batch()
                    if received % 400_000 == 0:
                        print(f"ES loaded {received:,} synthetic rows", flush=True)
    if rows:
        batch()
    es.post(f"/{index}/_refresh").raise_for_status()
    assert es.get(f"/{index}/_count").raise_for_status().json()["count"] == received


def verify(actual, expected):
    assert set(actual) == set(expected)
    for key, row in actual.items():
        target = expected[key]
        assert row[:4] == target[:4], (key,row,target)
        if target[4] is None:
            assert row[4] is None or row[4] == "—"
        else:
            assert math.isclose(row[4], target[4], abs_tol=1e-11)


def acceptance(private, kept, backend, files, expected, total, january, endpoint=None, index=None, revoke=None):
    from fastapi.testclient import TestClient
    from openpyxl import load_workbook

    from terminator.api.profiles_io import write_profile
    from terminator.config.profile import read_profile
    from terminator.data import dataset
    from terminator.data.revisions import storage
    from terminator.analysis.metrics.standalone import topic_text_review as tr

    os.environ.update(ENABLE_SCHEDULE="false", LLM_BASE_URL="", LLM_API_KEY="",
                      DAT_TOPIC_MEMBER_MAX_SCAN_ROWS=str(total+20), DAT_TOPIC_MEMBER_MAX_SPOOL_MIB="256",
                      DAT_TOPIC_MEMBER_MAX_WORD_WORK="5000000")
    if backend == "es":
        os.environ.update(ES_URL=endpoint, ES_INDEX=index, ES_PROFILE_BIND_INDEX=index,
                          ES_USERNAME="", ES_USER="", ES_PASSWORD="")
    api = importlib.import_module("terminator.api.app")
    path = private/"profiles"/"member_scale_906"
    path.mkdir(parents=True)
    api.PROFILES_DIR = path.parent
    api.REPO_ROOT = private
    api._jobs = {}
    cfg = read_profile(str(PROFILE))
    data = dict(cfg["data"])
    if backend == "duckdb":
        data["dataset_id"] = dataset.new_id()
    else:
        data.pop("dataset_id", None)
        data.update(engine="elasticsearch", es_index=index, connected_read_only=True)
    cfg["data"] = data
    cfg["metrics"]["metrics"][0]["topic_review_words"] = list(WORDS)
    cfg["report"]["outputs"] = {"markdown": [{"key":"md", "filename":"work.md"}]}
    wide = cfg["render"]["ledgers"]["member_words"]["sheets"][1]
    wide["columns"] = [
        {"key":key,"label":key} for key in ("record_scope","region","theme","sample_size","valid_text_rows",
            *(f"word_{slot}_{field}" for slot in range(1,len(WORDS)+1) for field in tr.TERM_MEASURES))
    ]
    receipt = cfg["render"]["ledgers"]["member_words"]["sheets"][2]
    receipt["columns"].extend({"key":key,"label":key} for key in tr.MEMBER_BUDGET_FIELDS)
    write_profile(path, {key:cfg[key] for key in ("data","metrics","report","render")})
    metric = cfg["metrics"]["metrics"][0]
    url = f"/api/profiles/{path.name}"

    with TestClient(api.create_app()) as client:
        if backend == "duckdb":
            for file in files:
                with file.open("rb") as fp:
                    r = client.post(url+"/import", files={"file":(file.name,fp,"text/csv")})
                    assert r.is_success,r.text
            assert r.json()["dataset"]["rowCount"] == total
        check = client.get(url+"/metric-check").raise_for_status().json()
        assert check["status"] == "passed" and any(x["kind"]=="member_word_budget" for x in check["findings"]), check

        def preview():
            return client.post("/api/metrics/preview", json={"profile":path.name, "metric":metric})

        quota = os.environ["DAT_TOPIC_MEMBER_MAX_SCAN_ROWS"]
        os.environ["DAT_TOPIC_MEMBER_MAX_SCAN_ROWS"] = "100"
        denied = preview()
        assert denied.status_code == 400 and f"{total:,}" in denied.text and "来源已确认" in denied.text, denied.text
        os.environ["DAT_TOPIC_MEMBER_MAX_SCAN_ROWS"] = quota
        wall = time.monotonic()
        cpu = time.process_time()
        job = client.post("/api/reports/run",json={"profile":path.name}).raise_for_status().json()["jobId"]
        while time.monotonic()-wall < 750:
            current = client.get("/api/reports/jobs/"+job).raise_for_status().json()
            if current["status"] not in {"queued","running"}:
                break
            time.sleep(1)
        assert current["status"] == "done", current
        [item] = [o for o in current["outputs"] if o["name"].endswith(".xlsx")]
        binary = client.get(f"/api/reports/jobs/{job}/files/{quote(item['name'])}").raise_for_status().content
        elapsed, used_cpu = time.monotonic()-wall,time.process_time()-cpu
        manifest = json.loads((Path(item["path"]).parent.parent/"manifest.json").read_text())
        assert manifest["mock"] is False
        if kept:
            (kept/f"{backend}-{job}.xlsx").write_bytes(binary)
        workbook = load_workbook(BytesIO(binary), read_only=True, data_only=True)
        try:
            verify({r[:4]:r[4:9] for r in list(workbook["范围词位"].values)[1:]}, expected[0])
            flattened = {}
            for scope, site, tag, sample, denom, *terms in list(workbook["词位宽表"].values)[1:]:
                for slot in range(1,len(WORDS)+1):
                    flattened[scope,site,tag,slot] = (sample,denom,*terms[3*(slot-1):3*slot])
            verify(flattened, expected[0])
            headlines, values = tuple(workbook["覆盖状态"].values)
            scope = dict(zip(headlines,values,strict=True))
            assert scope["状态"] == "ok" and scope["范围输入"] == total
            assert not any(word in str([list(ws.values) for ws in workbook.worksheets]) for word in ("温度高","温温温","large"))
        finally:
            workbook.close()
        scratch = storage(path)/"member-scratch"
        assert not list(scratch.glob("terminator-members-*"))
        reply = client.put(url,json={"data":{**data,"target_month":"2026-01"}})
        assert reply.is_success,reply.text
        reduced = preview().raise_for_status().json()
        assert reduced["mock"] is False and reduced["data"][tr.MEMBER_SCOPES][0]["input_rows"] == january
        verify({(r["record_scope"],r["region"],r["theme"],r["word_slot"]):
                    (r["sample_size"],r["valid_text_rows"],*(r[f] for f in tr.TERM_MEASURES))
                for r in reduced["data"][tr.MEMBER_WORDS]}, expected[1])
        assert not list(scratch.glob("terminator-members-*"))
        if revoke:
            def listings():
                return [client.get(route, params={"profile":path.name}).raise_for_status().json()
                        for route in ("/api/reports/jobs", "/api/reports/history")]
            before = listings()
            revoke()
            refused = client.post("/api/reports/run", json={"profile":path.name})
            assert refused.status_code == 403 and "已连接索引不可读" in refused.text, refused.text
            assert listings() == before
            assert not list(scratch.glob("terminator-members-*"))
    print(json.dumps({"engine":backend,"formal_job":job,"rows":total,"first_month_rows":january,
                      "formal_download_wall_seconds":round(elapsed,3), "formal_cpu_seconds":round(used_cpu,3),
                      "driver_peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                      "completed":scope, "long_wide_sql_matched":True,"first_month_sql_matched":True,
                      "known_low_budget_refused":True,"scratch_empty":True,
                      "revoked_source_no_delivery": bool(revoke)},ensure_ascii=False),flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--scratch", type=Path, required=True)
    p.add_argument("--rows", type=int, default=2_100_001)
    p.add_argument("--es-port", type=int)
    p.add_argument("--es-cluster")
    p.add_argument("--keep-workbook", action="store_true")
    args = p.parse_args()
    if not 128 <= args.rows <= 2_100_001:
        p.error("use 128–2,100,001 rows")
    if (args.es_port is None) != (args.es_cluster is None) or args.es_port is not None and (
            not 1024 < args.es_port < 65536 or not re.fullmatch(r"dat-906-[a-z0-9-]{6,48}", args.es_cluster)):
        p.error("requires both a dedicated loopback port and a dat-906- synthetic cluster name")
    kept = args.scratch if args.keep_workbook else None
    with tempfile.TemporaryDirectory(prefix="member-scale-906-",dir=args.scratch) as folder:
        root = Path(folder)
        csvs, january = fixture(root,args.rows)
        began = time.monotonic()
        expected = oracle(csvs,root)
        print(f"Independent SQL verified fixture in {time.monotonic()-began:.3f}s",flush=True)
        if args.es_port is None:
            acceptance(root,kept,"duckdb",csvs,expected,args.rows,january)
        else:
            endpoint = f"http://127.0.0.1:{args.es_port}"
            index = "synthetic-906-"+uuid4().hex
            with httpx.Client(base_url=endpoint,timeout=120,trust_env=False) as es:
                info = es.get("/").raise_for_status().json()
                if info.get("cluster_name") != args.es_cluster or not info.get("cluster_uuid") or info["cluster_uuid"] == "_na_":
                    raise RuntimeError("Unexpected local test-cluster identity")
                try:
                    began = time.monotonic()
                    initialize_es(es,index,csvs)
                    print(f"ES {info['version']['number']} loaded in {time.monotonic()-began:.3f}s",flush=True)
                    acceptance(root,kept,"es",csvs,expected,args.rows,january,endpoint,index,
                               revoke=lambda: es.delete(f"/{index}").raise_for_status())
                finally:
                    deleted = es.delete(f"/{index}")
                    if deleted.status_code != 404:
                        deleted.raise_for_status()


if __name__ == "__main__":
    main()
