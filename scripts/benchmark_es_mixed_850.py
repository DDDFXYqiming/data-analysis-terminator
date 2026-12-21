"""Synthetic, isolated ES #850 benchmark; no production connection is accepted."""
from __future__ import annotations

import argparse
import io
import json
import os
import resource
import sys
import time
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from urllib.parse import quote, urlsplit
from uuid import uuid4

import duckdb
from docx import Document
from elasticsearch import Elasticsearch, helpers
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.analysis.metrics.standalone import duplicate_intake as intake
from terminator.api.profiles_io import write_profile
from terminator.config.settings import get_settings

FIELDS = dict(period="keyword", branch="keyword", loan="keyword", note="text", opened="keyword", closed="keyword")
GROUP = intake.GROUP_RESULT
NAME = "mixed_es_benchmark"
BRANCHES = ("东", "西", "南", "北")
INTAKE = {"id": "intake", "module": "duplicate_groups", intake.MODE: True,
          intake.MONTH: "period", "province_field": "branch", "record_field": "loan",
          "content_field": "note", intake.GROUP_ROWS: True, intake.ID_MODE: intake.SAFE_INTEGER}

TABLES = (
    ("全局核验", "intake", "intake_summary_rows", ("observed_rows", "valid_id_rows", "global_distinct_ids",
                                            "global_id_excess", "scan_state", "id_coverage_state")),
    ("分组核验", "intake", GROUP, ("month", "group_id", "observed_rows", "valid_id_rows", "distinct_ids", "id_excess")),
    ("分馆统计", "facts", "items", ("branch", "count")),
    ("时长核验", "duration_by_branch", "region_rows", ("key", "total", "overdue")),
    ("月份时长", "duration_by_month", "month_rows", ("key", "total", "overdue")),
)


def event(i, keys, width, *, corrected=False):
    branch = BRANCHES[i % len(BRANCHES)]
    period = f"2026-0{1 + (i // 4) % 2}"
    value = i % keys
    identifier = None if i % 17 == 0 else value if i % 13 == 0 else str(value).zfill(7) if i % 11 == 0 else str(value)
    return dict(period=period, branch=branch, loan=identifier,
                note=f"借阅备注-{i % keys:07d}" + "r" * width, opened="20260108080000",
                closed="20260110080000" if i % 5 == 0 and not corrected else "20260108100000")


def oracle(rows, keys, *, corrected=False, threshold=24):
    with duckdb.connect(":memory:", config={"threads": 1}) as db:
        db.execute(f"""CREATE VIEW source AS SELECT
            '2026-0' || (1 + (i // 4) % 2) AS m,
            ['东','西','南','北'][(i % 4) + 1] AS r,
            CASE WHEN i % 17 = 0 THEN NULL WHEN i % 13 = 0 THEN CAST(i % {keys} AS VARCHAR)
            WHEN i % 11 = 0 THEN LPAD(CAST(i % {keys} AS VARCHAR), 7, '0')
            ELSE CAST(i % {keys} AS VARCHAR) END AS identifier,
            CASE WHEN i % 5 = 0 AND NOT ({str(corrected).upper()} AND i = 0) THEN 48 ELSE 2 END AS hours
            FROM range({rows}) AS T(i)""")
        counts = "COUNT(*),COUNT(identifier),COUNT(DISTINCT identifier),COUNT(identifier)-COUNT(DISTINCT identifier)"
        total = db.execute(f"SELECT {counts} FROM source").fetchone()
        group = db.execute(f"SELECT m,r,{counts} FROM source GROUP BY m,r ORDER BY m,r").fetchall()
        # The neutral oracle independently determines ordering by the original
        # UTF-8 labels; the workbook only carries anonymous group tokens.
        regions = sorted({item[1] for item in group})
        return {"全局核验": [(*total, "complete", "partial")],
                "分组核验": [(m, f"R{regions.index(r)+1:05d}", *rest) for m,r,*rest in group],
                "分馆统计": db.execute("SELECT r,COUNT(*) FROM source GROUP BY r ORDER BY r").fetchall(),
                "时长核验": db.execute(f"SELECT r,COUNT(*),COUNT(*) FILTER(WHERE hours>{threshold}) FROM source GROUP BY r").fetchall(),
                "月份时长": db.execute(f"SELECT m,COUNT(*),COUNT(*) FILTER(WHERE hours>{threshold}) FROM source GROUP BY m").fetchall()}


def profile(index, *, title="合成图书借阅统计", hours=24):
    duration = {"module": "elapsed_duration_audit", "duration_start_field": "opened",
                "duration_end_field": "closed", "duration_region_field": "branch",
                "duration_month_field": "period", "duration_limit_hours": hours}
    metrics = [INTAKE,
               {"id": "facts", "module": "aggregate", "dimensions": [{"key": "branch", "field": "branch"}],
                "measures": [{"key": "count", "op": "count", "unit": "条"}]},
               {**duration, "id": "duration_by_branch"},
               {**duration, "id": "duration_by_month", "duration_quality_axes": ["@month", "branch"]}]
    blocks, ledgers = [], {}
    for i, (name, metric, rows, fields) in enumerate(TABLES):
        columns = [{"key": key, "label": key} for key in fields]
        stop = {"metric": metric, "rows": rows, "columns": columns}
        blocks.append({"type": "table", "title": name, **stop})
        ledgers[f"ledger_{i}"] = {"metric": metric, "sheets": [{"sheet_name": name, **stop}]}
    return {"data": {"engine": "elasticsearch", "adapter": "field_pool", "es_index": index,
                     "connected_read_only": True, "required_fields": list(FIELDS), "field_types": FIELDS},
            "metrics": {"metrics": metrics},
            "report": {"title": title, "outputs": {"docx": [{"key": "evidence", "filename": "借阅简报.docx"}]},
                       "chapters": [{"id": "ch", "number": 1, "title": "借阅",
                                     "sections": [{"id": "s", "title": "核对", "renderer": "table_section",
                                                   "metrics": [m["id"] for m in metrics]}]}]},
            "render": {"docx": {"header_text": "{report_title}"},
                       "content_templates": {"sections": {"s": {"blocks": blocks}}}, "ledgers": ledgers}}


def values(rows):
    return sorted(tuple(str(cell) for cell in row) for row in rows)


def compare_artifacts(files, expected):
    wb = load_workbook(io.BytesIO(files[".xlsx"]), data_only=True, read_only=True)
    try:
        for name, _, _, fields in TABLES:
            data = list(wb[name].values)
            header = next(i for i, row in enumerate(data) if tuple(row[:len(fields)]) == fields)
            assert values(r[:len(fields)] for r in data[header+1:] if r[0] is not None) == values(expected[name]), name
    finally:
        wb.close()
    rendered = [[[cell.text for cell in row.cells] for row in t.rows] for t in Document(io.BytesIO(files[".docx"])).tables]
    for name, _, _, fields in TABLES:
        matches = [t for t in rendered if tuple(t[0]) == fields]
        # The two elapsed tables have equal schemas but distinct keyed rows.
        assert sum(values(t[1:]) == values(expected[name]) for t in matches) == 1, name


@contextmanager
def probe(root):
    stop, sample = Event(), {"temp_disk_bytes": 0, "rss_kib": 0}
    started, cpu = time.monotonic(), time.process_time()

    def observe():
        while not stop.is_set():
            disk = 0
            for path in root.rglob("keys.sqlite3"):
                try:
                    disk += path.stat().st_blocks * 512
                except FileNotFoundError:
                    pass
            sample["temp_disk_bytes"] = max(sample["temp_disk_bytes"], disk)
            try:
                lines = Path("/proc/self/status").read_text().splitlines()
                rss = int(next(x.split()[1] for x in lines if x.startswith("VmRSS:")))
            except (OSError, StopIteration):
                rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            sample["rss_kib"] = max(sample["rss_kib"], rss)
            stop.wait(.15)

    worker = Thread(target=observe, daemon=True)
    worker.start()
    try:
        yield sample
    finally:
        stop.set()
        worker.join()
        sample.update(wall_seconds=round(time.monotonic()-started, 3), cpu_seconds=round(time.process_time()-cpu, 3))


def job(client, root, label, expected=None, *, expected_title=None):
    with probe(root) as usage:
        check = client.get(f"/api/profiles/{NAME}/source-check?includeStats=true")
        assert check.is_success, check.text
        print(label, "preflight", [(x["metric"], x["work"], x["reason"], x.get("estimatedRows"))
                                  for x in check.json().get("generationWork", [])], flush=True)
        start = client.post("/api/reports/run", json={"profile": NAME})
        assert start.is_success, start.text
        token = start.json()["jobId"]
        now = time.monotonic()
        while time.monotonic() - now < 1800:
            state = client.get(f"/api/reports/jobs/{token}").json()
            if state["status"] not in ("queued", "running"):
                break
            time.sleep(.5)
        assert state["status"] == "done", state.get("error") or state["status"]
        files = {}
        for item in state["outputs"]:
            name = item["name"]
            fmt = Path(name).suffix
            if fmt in (".docx", ".xlsx"):
                reply = client.get(f"/api/reports/jobs/{token}/files/{quote(name, safe='')}")
                assert reply.status_code == 200, reply.text
                files[fmt] = reply.content
        assert files.keys() == {".docx", ".xlsx"}
        manifest = next((root/"outputs").glob(f"report_*-{token}/manifest.json"))
        manifest_data = json.loads(manifest.read_text())
        assert manifest_data["mock"] is False
    if expected_title:
        doc = Document(io.BytesIO(files[".docx"]))
        assert manifest_data["title"] == expected_title
        assert expected_title in "\n".join(p.text for section in doc.sections for p in section.header.paragraphs)
    if expected is not None:
        compare_artifacts(files, expected)
    assert not list((root/"data"/"computed").rglob("keys.sqlite3"))
    print(label, "job", token, "independently checked Word/XLSX", usage, flush=True)
    return check.json().get("generationWork", [])


def exercise_stops(client, admin, index, target, root, args):
    from terminator.agent_core import TerminatorAgent
    from terminator.progress import PreviewCancelled

    def cancelled(stage, _done, _total, message):
        if stage == "metrics" and "正在读取下一页" in message:
            raise PreviewCancelled("合成验收：第一非空页后取消")

    def open_contexts():
        return admin.indices.stats(index=index, metric="search")["indices"][index]["total"]["search"]["open_contexts"]

    try:
        TerminatorAgent().analyze(profile_path=str(target), skip_llm=True, on_progress=cancelled)
    except PreviewCancelled:
        assert open_contexts() == 0
        assert not list((root/"data"/"computed").rglob("keys.sqlite3"))
        print("real ES cancellation after first accepted page: zero PIT contexts, zero temporary SQLite", flush=True)
    else:
        raise AssertionError("cancellation checkpoint not reached")

    body = {**event(0,args.keys,args.width), "period": "202603", "note": "长" * 240_000}
    admin.index(index=index,id="oversized-synthetic",document=body,refresh=True)
    parts = profile(index, title="硬上限只验一条合成备注")
    parts["data"].update(target_month="202603", month_field="period")
    write_profile(target,parts)
    os.environ["ES_INTAKE_PAGE_BYTES"] = str(256 * 1024)
    get_settings.cache_clear()
    before = set((root/"outputs").glob("report_*"))
    response = client.post("/api/reports/run", json={"profile": NAME})
    assert response.is_success, response.text
    token = response.json()["jobId"]
    for _ in range(120):
        reply = client.get(f"/api/reports/jobs/{token}").json()
        if reply["status"] not in ("queued", "running"):
            break
        time.sleep(.2)
    assert reply["status"] == "error" and "响应超过读取硬上限" in reply["error"], reply
    assert not reply.get("outputs") and set((root/"outputs").glob("report_*")) == before
    assert open_contexts() == 0 and not list((root/"data"/"computed").rglob("keys.sqlite3"))
    print("real ES hard response cap job",token,"no files/PIT/temporary SQLite remained",flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=20_000)
    parser.add_argument("--keys", type=int, default=1200)
    parser.add_argument("--width", type=int, default=24)
    parser.add_argument("--page-rows", type=int, default=4096)
    parser.add_argument("--page-bytes", type=int, default=4*1024**2)
    parser.add_argument("--compare-baseline", action="store_true")
    parser.add_argument("--exercise-reuse", action="store_true")
    parser.add_argument("--scratch", required=True)
    args = parser.parse_args()
    url = os.environ["DAT_850_SYNTHETIC_ES_URL"]
    admin_password = os.environ["DAT_850_SYNTHETIC_ES_PASSWORD"]
    destination = urlsplit(url)
    if destination.scheme != "http" or destination.hostname != "127.0.0.1" or not destination.port or destination.username:
        parser.error("only an isolated loopback ES service without URL credentials")
    if not (17 <= args.rows <= 2**21 and 2 <= args.keys <= 10**5 and 1 <= args.width <= 450):
        parser.error("synthetic benchmark size/width outside intended resource budget")
    index = f"dat-test-850-{uuid4().hex}"
    ident = index.replace("-", "_")
    username, role, password = ident+"_reader", ident+"_role", uuid4().hex + "Aa1"
    profile_parts = profile(index)
    with TemporaryDirectory(prefix="dat-850-", dir=args.scratch) as directory, Elasticsearch(
            url, basic_auth=("elastic", admin_password), request_timeout=120, max_retries=0) as es:
        root = Path(directory)
        es.indices.create(index=index, settings={"number_of_shards": 1, "number_of_replicas": 0,
                                               "refresh_interval": "-1"},
                          mappings={"properties": {name: {"type": kind, **({"index": False} if name == "note" else {})}
                                                  for name,kind in FIELDS.items()}})
        try:
            es.security.put_role(name=role, cluster=["monitor"], indices=[{
                "names": [index], "privileges": ["read", "view_index_metadata", "monitor"]}])
            es.security.put_user(username=username, password=password, roles=[role])
            before = time.monotonic()
            count, failed = helpers.bulk(es, ({"_index": index, "_id": str(i), "_source": event(i,args.keys,args.width)}
                                             for i in range(args.rows)), chunk_size=1800, max_chunk_bytes=4*1024**2)
            assert count == args.rows and not failed
            es.indices.refresh(index=index)
            print("synthetic ES", es.info()["version"]["number"], args.rows, "rows", args.width,
                  "remark padding bytes", "indexed_seconds", round(time.monotonic()-before,3), flush=True)

            os.environ.update(ES_URL=url, ES_PROFILE_BIND_INDEX=index, ES_USER=username, ES_PASSWORD=password,
                              ES_INTAKE_PAGE_ROWS=str(args.page_rows), ES_INTAKE_PAGE_BYTES=str(args.page_bytes), LLM_BASE_URL="", LLM_MODEL="", LLM_API_KEY="",
                              ENABLE_SCHEDULE="false", UPLOAD_REPORT_ENABLED="false")
            os.environ.pop("ES_USERNAME", None)
            get_settings.cache_clear()
            api = import_module("terminator.api.app")
            api.REPO_ROOT, api.PROFILES_DIR = root, root/"profiles"
            target = api.PROFILES_DIR/NAME
            target.mkdir(parents=True)
            write_profile(target, profile_parts)
            with TestClient(api.create_app()) as client:
                expect = oracle(args.rows,args.keys)
                if args.compare_baseline:
                    os.environ["ES_INTAKE_PAGE_ROWS"] = "256"
                    get_settings.cache_clear()
                    job(client,root,"cold fixed ceiling 256",expect)
                    os.environ["ES_INTAKE_PAGE_ROWS"] = str(args.page_rows)
                    get_settings.cache_clear()
                cold = job(client,root,"cold adaptive ceiling "+str(args.page_rows),expect)
                assert all(i["work"] != "reuse" for i in cold)
                if args.exercise_reuse:
                    changed_title = "同一数据只改标题"
                    parts = profile(index, title=changed_title)
                    save = client.put(f"/api/profiles/{NAME}", json={"parts": {"report": parts["report"]}})
                    assert save.is_success, save.text
                    warm = job(client,root,"title only",expect,expected_title=changed_title)
                    assert len(warm) == 4 and all(i["work"] == "reuse" for i in warm), warm
                    es.index(index=index,id="0",document=event(0,args.keys,args.width,corrected=True),refresh=True)
                    changed = job(client,root,"same count update",oracle(args.rows,args.keys,corrected=True))
                    assert all(i["work"] != "reuse" for i in changed), changed
                    es.index(index=index,id=str(args.rows),document=event(args.rows,args.keys,args.width),refresh=True)
                    written = job(client,root,"append",oracle(args.rows+1,args.keys,corrected=True))
                    assert all(i["work"] != "reuse" for i in written), written
                    save = client.put(f"/api/profiles/{NAME}", json={"parts": {"metrics": profile(index,hours=60)["metrics"]}})
                    assert save.is_success, save.text
                    changed = job(client,root,"threshold",oracle(args.rows+1,args.keys,corrected=True,threshold=60))
                    assert all(i["work"] != "reuse" for i in changed), changed
                    es.security.disable_user(username=username)
                    check = client.get(f"/api/profiles/{NAME}/source-check?includeStats=true")
                    assert not any(i["work"] == "reuse" for i in check.json().get("generationWork", [])), check.text
                    blocked = client.post("/api/reports/run", json={"profile": NAME})
                    assert not blocked.is_success, blocked.text
                    print("revoked user: no reused rows or published reports", blocked.status_code, flush=True)
                elif args.compare_baseline and args.width >= 300:
                    exercise_stops(client, es, index, target, root, args)
            print("ES index stats", es.indices.stats(index=index,metric="store,search")["indices"][index]["primaries"],
                  flush=True)
        finally:
            try:
                es.security.delete_user(username=username)
                es.security.delete_role(name=role)
            finally:
                es.indices.delete(index=index)


if __name__ == "__main__":
    sys.exit(main())
