#!/usr/bin/env python3
"""One synthetic ES index; compare the fixed old/new project trees through official report jobs.

Requires a disposable 8.17.4 Elasticsearch node on 127.0.0.1 with security enabled.
Export DAT_850_SYNTHETIC_ES_URL and DAT_850_SYNTHETIC_ES_PASSWORD as in #850.
Run seed, then run OLD/YOUR_BASELINE and run NEW from their separate PYTHONPATHs,
then cleanup. Only the explicitly recorded synthetic index/user/role are changed.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import io
import json
import os
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import quote, urlsplit
from uuid import uuid4

from docx import Document
from elasticsearch import Elasticsearch, helpers
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from scripts.benchmark_report_p0_850 import AXES, FIELDS, NAMES, make, probe

_COUNTERS = ("count", "valid_duration", "overdue", "valid_score", "mean_score")
_FIELDS = {**FIELDS, "reading": "double", "mark": "keyword", "cohort": "keyword", "review_theme": "keyword"}
_NAME = "duration_performance_882"


def record(i):
    group, r = divmod(i, 13)
    case = i % 11
    base = datetime(2024, 3, 1, 1) + timedelta(seconds=i)
    end = base + timedelta(hours=(-1 if case == 2 else 0 if case == 3 else 6 if case == 4 else 8))
    # Two exactly equal long raw texts per group, two deliberately close
    # short texts, then variable distinct text; no real source data.
    middle = f"synthetic device patrol g{group:05d}"
    if r < 2:
        note = middle + " " + "long repeated device condition " * 20
    elif r < 4:
        note = middle + (" temporarily reseated cable A" if r == 2 else " temporarily reseated cable B")
    else:
        note = f"synthetic row {i:06d} distinct area "+("cabinet " * (r + 15))
    return {**dict(zip(AXES, (str((i >> j) % 4) for j in range(len(AXES))), strict=True)),
            "begin_at": base.isoformat(sep=" ") if case != 0 else None,
            "end_at": end.isoformat(sep=" ") if case != 1 else None,
            "phase": "skip" if case == 5 else "done",
            "site": f"S{group % 4}", "grid": f"G{group:04d}", "period": "2024-03", "object_code": "machine",
            "cohort":"2024-04" if i<26 else "2024-03", "review_theme": str(group % 3),
            "day": base.isoformat(sep=" "), "loan": str(i), "note": note,
            "reading": (None, 1.5, 3.5, 4.5, 5.0, 7.0)[i % 6], "mark": "yes" if i % 3 == 0 else "no"}


def settings(index):
    common = make(index)
    common["data"].update(field_types=_FIELDS, required_fields=list(_FIELDS))
    supplied = common["metrics"]["metrics"]
    duration = [{**m, "duration_quality_score_field": "reading"} for m in supplied[:len(NAMES)]]
    opts = [
        {**duration[0], "id": "marked", "duration_quality_matched_field": "mark",
         "duration_quality_matched_values": ["yes"]},
        {**duration[0], "id": "binned", "duration_distribution_edges": ["2", "6"]},
        {**duration[0], "id": "missing", "duration_region_field": "site",
         "duration_quality_region_missing": True, "duration_quality_missing_fields": ["note"]},
    ]
    signals, similar, facts = [next(x for x in supplied if x["id"] == k) for k in ("signals", "similar", "facts")]
    similar = {**similar, "theme_field":"review_theme", "duplicate_similar_work_limit":100_000_000}
    exact = {**{key: val for key, val in signals.items() if not key.startswith("duplicate_joint_")}, "id": "exact"}
    metrics = [*duration, exact, signals, similar, *opts, facts]
    tables = [(f"时长{i}", m["id"], "quality_detail_rows",
               tuple(f"axis{j+1}" for j in range(len(NAMES[i]))) + _COUNTERS) for i, m in enumerate(duration)]
    tables += [
        ("标记", "marked", "quality_summary_rows", ("count", "matched", "valid_score", "mean_score")),
        ("分箱", "binned", "duration_distribution_summary_rows", ("total", "valid", "zero", "overdue", "invalid")),
        ("缺项", "missing", "quality_region_missing_rows", ("region", "role", "observed", "missing_count", "present_count")),
        ("原文精确", "exact", "exact_attribution_rows", ("province", "theme", "state", "involved_rows")),
        ("同组信号", "signals", "exact_joint_province_rows", ("province", "observed", "eligible", "monthly_leave_one")),
        ("相似", "similar", "similar_review_summary", ("observed", "compared", "candidate_pairs", "status")),
        ("来源统计", "facts", "items", ("site", "n", "done")),
    ]
    out = {"data": common["data"], "metrics": {"metrics": metrics}, "report": common["report"],
           "render": {"ledgers": {}, "content_templates": {"sections": {"s": {"blocks": []}}}}}
    out["report"]["chapters"][0]["sections"][0]["metrics"] = [m["id"] for m in metrics]
    for i, (title, metric, rows, fields) in enumerate(tables):
        block = {"metric": metric, "rows": rows, "columns": [{"key": key, "label": key, **({"number_display":{"kind":"number","digits":6,"group":False}}
                       if key=="mean_score" else {})} for key in fields]}
        out["render"]["ledgers"][f"t{i}"] = {"metric": metric, "sheets": [{"sheet_name": title, **block}]}
        out["render"]["content_templates"]["sections"]["s"]["blocks"].append({"type": "table", "title": title, **block})
    return out, tables


def oracle(n):
    """Independent integer/half-unit accounting, not the production collectors."""
    groups, keys = [defaultdict(Counter) for _ in NAMES], defaultdict(list)
    count = Counter()
    for i in range(n):
        row = record(i)
        status_and_valid = i % 11 not in (0, 1, 2, 5)
        overdue = i % 11 not in (0, 1, 2, 3, 4, 5)
        score = row["reading"]
        score_valid = score is not None and 1 <= score <= 5
        for axes, store in zip(NAMES, groups, strict=True):
            stats = store[tuple(row[k] for k in axes)]
            stats["count"] += 1
            stats["valid_duration"] += status_and_valid
            stats["overdue"] += overdue
            if score_valid:
                stats["valid_score"] += 1
                stats["sum2"] += int(2 * score)
        count["valid"] += status_and_valid
        count["overdue"] += overdue
        count["zero"] += i % 11 == 3
        count["marked"] += row["mark"] == "yes"
        count["valid_score"] += score_valid
        count["sum2"] += int(2 * score) if score_valid else 0
        keys[row["site"], row["grid"], row["note"]].append(row["kind"])
        count[row["site"]] += 1
        count[(row["site"],"done")] += row["phase"] == "done"
    attr, excess = Counter(), Counter()
    for (site, _, _), members in keys.items():
        if len(members) >= 2:
            excess[site] += len(members) - 1
            attr.update((site, theme, "matched") for theme in members)
    want = {}
    for i, store in enumerate(groups):
        want[f"时长{i}"] = [(*key, *(c[k] for k in _COUNTERS[:-1]),
                              round(c["sum2"] / (2 * c["valid_score"]), 6) if c["valid_score"] else None)
                             for key, c in store.items()]
    want["标记"] = [(n, count["marked"], count["valid_score"], round(count["sum2"] / (2 * count["valid_score"]), 6))]
    want["分箱"] = [(n, count["valid"], count["zero"], count["overdue"], n-count["valid"])]
    want["同组信号"] = [(site, count[site], count[site], excess[site]) for site in sorted(excess)]
    # Attribution also includes unmatched categories, whose definition is
    # independent from exact duplicate involvement. Compare the matched rows.
    want["原文精确"] = [(*key, amount) for key, amount in attr.items()]
    complete_groups,last=divmod(n,13)
    want["相似"]=[(n,2*complete_groups+max(0,min(last,4)-2),complete_groups+(last>=4),"ok")]
    want["来源统计"]=[(site,count[site],count[(site,"done")]) for site in sorted(excess)]
    return want


def normalize(row, header):
    keep = {"province", "theme", "state", "month", "region", "role", "status", "site"}
    return tuple(None if value in (None, "", "—", "-") else str(value) if key in keep or key.startswith("axis")
                 else str(Decimal(str(value).replace(",", "")).quantize(Decimal(".000001")).normalize())
                 for key, value in zip(header, row, strict=True))


def verify(files, tables, n):
    wanted = oracle(n)
    wb = load_workbook(io.BytesIO(files[".xlsx"]), data_only=True, read_only=True)
    doc = Document(io.BytesIO(files[".docx"]))
    word = [[tuple(x.text for x in r.cells) for r in table.rows] for table in doc.tables]
    assert len(word) == len(tables),(len(word),len(tables))
    canonical = {}
    try:
        for (title, _, _, header), native in zip(tables, word, strict=True):
            raw = list(wb[title].values)
            start = next(i for i, row in enumerate(raw) if row[:len(header)] == header)
            assert native[0] == header, (title,native[0],header)
            x = [normalize(row[:len(header)],header) for row in raw[start+1:] if row[0] is not None]
            w = [normalize(row,header) for row in native[1:]]
            # Copies are exact except Word's existing rendered numeric precision.
            assert sorted(w,key=repr) == sorted(x,key=repr), (title,w[:10],x[:10])
            canonical[title] = sorted(x,key=repr)
            if title in wanted:
                comparison = [row for row in x if row[2] == "matched"] if title == "原文精确" else x
                assert sorted(comparison,key=repr) == sorted([normalize(row,header) for row in wanted[title]],key=repr), title
            if title == "缺项":
                note = [row for row in x if row[1] == "字段：note"]
                assert len(note) == 4 and sum(Decimal(row[2]) for row in note) == n
                assert all(row[3] == "0" and row[4] == row[2] for row in note)
    finally:
        wb.close()
    return canonical


def download(client, job):
    deadline=monotonic()+240
    while monotonic()<deadline:
        receipt=client.get(f"/api/reports/jobs/{job}").raise_for_status().json()
        if receipt["status"] not in ("running","queued"):
            break
        sleep(.25)
    assert receipt["status"]=="done",receipt
    files={}
    for item in receipt["outputs"]:
        name=item["name"]
        ext=Path(name).suffix
        if ext in (".docx",".xlsx"):
            response=client.get(f"/api/reports/jobs/{job}/files/{quote(name,safe='')}")
            assert response.status_code==200,response.text[:200]
            files[ext]=response.content
    assert set(files)=={".docx",".xlsx"}
    return files


def run(es, url, state, dest, variant, probes):
    from importlib import import_module
    from terminator.api.profiles_io import write_profile
    from terminator.config.settings import get_settings
    from terminator.analysis.metrics.standalone import duplicate_groups
    from terminator.data.es_snapshot import PointInTime

    os.environ.update(ES_URL=url,ES_USER=state["reader"],ES_PASSWORD=state["password"],
                      LLM_BASE_URL="", LLM_MODEL="", LLM_API_KEY="",ENABLE_SCHEDULE="false",UPLOAD_REPORT_ENABLED="false")
    get_settings.cache_clear()
    index,n=state["index"],state["n"]
    root=dest/variant
    profile=root/"profiles"/_NAME
    profile.mkdir(parents=True)
    api=import_module("terminator.api.app")
    api.REPO_ROOT=root
    api.PROFILES_DIR=root/"profiles"
    parts,tables=settings(index)
    write_profile(profile,parts)

    pages=PointInTime.pages
    meters=Counter()
    active={}
    def measured(self,*a,**kw):
        meters["rounds"]+=1
        for page in pages(self,*a,**kw):
            meters["pages"]+=1
            meters["rows"]+=len(page["hits"]["hits"])
            yield page
    PointInTime.pages=measured
    ExactRows=duplicate_groups.ExactRows
    class Metered(ExactRows):
        def __init__(self):
            super().__init__()
            meters["exact_opens"]+=1
            active[id(self)]=0
        def add_page(self,rows):
            super().add_page(rows)
            meters["exact_writes"]+=len(rows)
            active[id(self)]=(self.db.execute("pragma page_count").fetchone()[0] *
                              self.db.execute("pragma page_size").fetchone()[0])
            meters["exact_logical_peak"]=max(meters["exact_logical_peak"],sum(active.values()))
        def close(self):
            super().close()
            active.pop(id(self),None)
    duplicate_groups.ExactRows=Metered
    with TestClient(api.create_app()) as client:
        with probe(root) as perf:
            response=client.post("/api/reports/run",json={"profile":_NAME}).raise_for_status()
            jid=response.json()["jobId"]
            print("FORMAL_START",variant,jid,n,flush=True)
            files=download(client,jid)
        assert not active,active
        for ext,body in files.items():
            (root/f"formal{ext}").write_bytes(body)
        result={"job":jid,"row_count":n,**perf,**meters}
        (root/"metrics.json").write_text(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True))
        items=verify(files,tables,n)
        (root/"tables.json").write_text(json.dumps(items,ensure_ascii=False,sort_keys=True))
        print("FORMAL_VERIFIED",variant,result,flush=True)
        if probes:
            test_reuse(es, client, root, parts, state)


def test_reuse(es, client, root, parts, state):
    # The ordinary raw attribution metric is deliberately not on the
    # whole-report reuse allowlist. Seal three eligible consumers on the
    # small cohort with the formal entry point, not structural preview.
    probe_name = "duration_receipt_882"
    probe_profile = root/"profiles"/probe_name
    probe_profile.mkdir(parents=True)
    from terminator.api.profiles_io import write_profile

    subset = {"duration_0", "facts", "signals"}
    cfg = {"data": {**parts["data"], "month_field": "cohort", "target_month": "2024-04"},
           "metrics": {"metrics": [m for m in parts["metrics"]["metrics"] if m["id"] in subset]},
           "report": json.loads(json.dumps(parts["report"])),
           "render": {"content_templates": {"sections": {"s": {"blocks": []}}}}}
    cfg["report"]["chapters"][0]["sections"][0]["metrics"] = sorted(subset)
    cfg["render"]["content_templates"]["sections"]["s"]["blocks"] = [
        b for b in parts["render"]["content_templates"]["sections"]["s"]["blocks"] if b["metric"] in subset]
    write_profile(probe_profile, cfg)

    road = f"/api/profiles/{probe_name}/source-check?includeStats=true"
    def work():
        payload = client.get(road).raise_for_status().json()
        return {x["metric"]: x["work"] for x in payload["generationWork"]}
    def save(body):
        client.put(f"/api/profiles/{probe_name}", json={"parts": body}).raise_for_status()

    jid = client.post("/api/reports/run", json={"profile": probe_name}).raise_for_status().json()["jobId"]
    print("PROBE_FORMAL_START", jid, flush=True)
    # The small probe deliberately has no ledger tables.
    state_url = f"/api/reports/jobs/{jid}"
    for _ in range(160):
        receipt = client.get(state_url).raise_for_status().json()
        if receipt["status"] not in ("running", "queued"):
            break
        sleep(.25)
    assert receipt["status"] == "done" and receipt["outputs"], receipt
    assert work() == dict.fromkeys(subset, "reuse"), work()
    save({"report": {**cfg["report"], "title": "只改样式"}})
    assert work() == dict.fromkeys(subset, "reuse"), work()
    print("DISPLAY_REUSE_VERIFIED", jid, flush=True)

    changed = [{**m, "duration_limit_hours": 8} if m["id"] == "duration_0" else m for m in cfg["metrics"]["metrics"]]
    save({"metrics": {"metrics": changed}})
    assert work()["duration_0"] == "scan", work()
    save({"metrics": cfg["metrics"]})
    assert work() == dict.fromkeys(subset, "reuse"), work()
    print("RULE_INVALIDATION_VERIFIED", flush=True)

    i = state["n"]
    es.index(index=state["index"], id=str(i), document={**record(i), "cohort": "2024-04"}, refresh=True)
    changed_source = work()
    assert changed_source == {"duration_0":"scan", "facts":"query", "signals":"scan"}, changed_source
    print("APPEND_INVALIDATION_VERIFIED", changed_source, flush=True)

    es.security.put_role(name=state["role"], cluster=["monitor"], indices=[])
    deny = client.get(road)
    assert deny.status_code != 200 or not any(x["work"]=="reuse" for x in (deny.json().get("generationWork") or [])), deny.text
    attempt = client.post("/api/reports/run", json={"profile": probe_name})
    if attempt.is_success:
        denied_id = attempt.json()["jobId"]
        for _ in range(160):
            denied = client.get(f"/api/reports/jobs/{denied_id}").raise_for_status().json()
            if denied["status"] not in ("running", "queued"):
                break
            sleep(.25)
        assert denied["status"] == "error" and not denied.get("outputs"), denied
    else:
        assert 400 <= attempt.status_code < 500, attempt.text
    print("REVOKE_REFUSED_NEW_OUTPUT", deny.status_code, attempt.status_code, flush=True)


def micro():
    from statistics import median
    from time import process_time
    from terminator.analysis.metrics.standalone.elapsed_duration_audit import Module
    from terminator.config.schema import MetricDefinition

    m = Module()
    base = datetime(2024, 3, 1, 1)
    scope = {"data_profile": {"engine": "elasticsearch", "field_types": _FIELDS}}
    for dispersed in (False, True):
        rows=[]
        for i in range(8192):
            start=base+timedelta(seconds=i if dispersed else 0)
            src={**dict(zip(AXES,(str((i>>j)%4) for j in range(len(AXES))),strict=True)),
                 "begin_at":start.isoformat(sep=" "), "end_at":(start+timedelta(hours=8)).isoformat(sep=" "),
                 "phase":"done", "reading":3.5}
            rows.append({"_source":src})
        for scored in (False, True):
            ds = [MetricDefinition(f"duration_{i}", m.module, params={
                "duration_start_field":"begin_at", "duration_end_field":"end_at", "duration_status_field":"phase",
                "duration_status_values":["done"], "duration_limit_hours":6, "duration_quality_axes":list(axes),
                **({"duration_quality_score_field":"reading"} if scored else {}),
            }) for i,axes in enumerate(NAMES)]
            fields = list(dict.fromkeys(f for d in ds for f in m.scan_fields(d)))
            samples=[]
            for _ in range(3):
                consume, finish = m.record_family(ds, scope, fields)
                then = process_time()
                consume(rows)
                result = [finish(d.id) for d in ds]
                samples.append(process_time()-then)
                for item in result:
                    counts=item["quality_summary_rows"][0]
                    assert counts["count"]==counts["overdue"]==8192
                    assert counts["valid_score"]==(8192 if scored else None)
                    assert counts["mean_score"]==(3.5 if scored else None)
            print("MICRO", {"dispersed":dispersed,"score":scored,"median_cpu":median(samples)})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("seed","run","verify","probe","micro","cleanup"))
    p.add_argument("directory",type=Path)
    p.add_argument("--rows",type=int,default=49152)
    p.add_argument("--variant",choices=("old","new"))
    p.add_argument("--probes",action="store_true")
    args=p.parse_args()
    if args.action=="micro":
        micro()
        return
    if args.action=="verify":
        assert args.variant
        root=args.directory/args.variant
        n=json.loads((root/"metrics.json").read_text())["row_count"]
        _,tables=settings("local_readback_only")
        paths={ext:(root/f"formal{ext}").read_bytes() for ext in (".docx",".xlsx")}
        items=verify(paths,tables,n)
        (root/"tables.json").write_text(json.dumps(items,ensure_ascii=False,sort_keys=True))
        print("FORMAL_READBACK_VERIFIED",args.variant)
        return
    url=os.environ["DAT_850_SYNTHETIC_ES_URL"]
    pw=os.environ["DAT_850_SYNTHETIC_ES_PASSWORD"]
    dest=urlsplit(url)
    assert dest.scheme=="http" and dest.hostname=="127.0.0.1" and dest.port and not dest.username
    sentinel=args.directory/"state.json"
    with Elasticsearch(url,basic_auth=("elastic",pw),request_timeout=100) as es:
        assert es.info()["version"]["number"]=="8.17.4"
        if args.action=="seed":
            assert 26 <= args.rows <= 50000 and not sentinel.exists()
            ident=uuid4().hex
            state={"index":f"dat-882-lab-{ident}","reader":f"dat_882_reader_{ident}","role":f"dat_882_role_{ident}",
                   "password":uuid4().hex+"Aa1","n":args.rows}
            args.directory.mkdir(exist_ok=True)
            with sentinel.open("x") as handle:
                sentinel.chmod(0o600)
                json.dump(state,handle)
            es.indices.create(index=state["index"],settings={"number_of_shards":1,"number_of_replicas":0,
                "refresh_interval":"-1"},mappings={"properties":{k:{"type":v,**({"index":False} if k=="note" else {})}
                                                                       for k,v in _FIELDS.items()}})
            es.security.put_role(name=state["role"],cluster=["monitor"],indices=[
                {"names":[state["index"]],"privileges":["read","monitor","view_index_metadata"]}])
            es.security.put_user(username=state["reader"],password=state["password"],roles=[state["role"]])
            count,errors=helpers.bulk(es,({"_index":state["index"],"_id":str(i),"_source":record(i)}
                                         for i in range(args.rows)),chunk_size=1400,max_chunk_bytes=4*1024**2)
            assert count==args.rows and not errors
            es.indices.refresh(index=state["index"])
            print("SEED_READY",count,flush=True)
        else:
            data=json.loads(sentinel.read_text())
            assert data["index"].startswith("dat-882-lab-") and data["reader"].startswith("dat_882_reader_")
            assert data["role"].startswith("dat_882_role_")
            if args.action == "probe":
                from importlib import import_module
                from terminator.config.settings import get_settings

                os.environ.update(ES_URL=url,ES_USER=data["reader"],ES_PASSWORD=data["password"],
                                  LLM_BASE_URL="",LLM_MODEL="",LLM_API_KEY="",ENABLE_SCHEDULE="false",
                                  UPLOAD_REPORT_ENABLED="false")
                get_settings.cache_clear()
                root=args.directory/"probe"
                module=import_module("terminator.api.app")
                module.REPO_ROOT=root
                module.PROFILES_DIR=root/"profiles"
                with TestClient(module.create_app()) as client:
                    test_reuse(es, client, root, settings(data["index"])[0], data)
            elif args.action=="run":
                assert args.variant
                run(es,url,data,args.directory,args.variant,args.probes)
            else:
                es.options(ignore_status=404).security.delete_user(username=data["reader"])
                es.options(ignore_status=404).security.delete_role(name=data["role"])
                es.options(ignore_status=404).indices.delete(index=data["index"])
                sentinel.unlink()


if __name__=="__main__":
    main()
