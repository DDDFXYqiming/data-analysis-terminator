#!/usr/bin/env python3
"""Verify one synthetic borrowing report against independent SQL and real downloads."""
from __future__ import annotations

import argparse
import importlib
import io
import multiprocessing
import os
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.api.profiles_io import write_profile
from terminator.data import dataset

MiB = 1024**2
NAME = "synthetic_borrowing_853"
TYPES = dict(month="keyword", branch="keyword", ticket="keyword", body="text", authority="keyword")
SCOPE = {"field":"authority", "op":"eq", "value":"visible"}
SQL_SCOPE = " WHERE c4 = 'visible' "


def fixture(n):
    body = "合成借阅记录" * 17  # 306 UTF-8 bytes; equality depends on the entire text.
    for i in range(n):
        yield dict(month=f"2026-0{1+(i%2)}", branch="East" if i%4<2 else "West",
                   ticket=f"{i:09}", body=body, authority="visible")
    for month, branch, ticket, text, scope in (
        ("2026-01","West","000000000",body+"末","visible"),
        ("2026-02","East","000000000",body,"visible"),
        ("2026-02","East","0",body,"visible"),
        ("2026-02","East",None,None,"visible"),
        ("2026-02","East"," ",None,"visible"),
        ("unknown","East","000000000",None,"visible"),
        ("2026-02","East","private",None,"hidden"),
    ):
        yield dict(zip(TYPES,(month,branch,ticket,text,scope),strict=True))


def design():
    metrics = [
        {"id":"intake","module":"duplicate_groups","duplicate_intake_audit":True,
         "duplicate_intake_month_field":"month","province_field":"branch","record_field":"ticket","content_field":"body"},
        {"id":"groups","module":"aggregate","dimensions":[{"key":"branch","field":"branch"}],
         "measures":[{"key": label, "op": op, "keys":["ticket"]} for label,op in
                     (("unique","key_distinct"),("extra","extra_rows"),("missing","key_missing"))]},
    ]
    tables = [
        ("全局","intake","intake_summary_rows",("observed_rows","global_distinct_ids","global_id_excess","missing_id_rows")),
        ("分月","intake","intake_month_rows",("month","distinct_ids","regional_distinct_ids","month_id_excess","distinct_texts")),
        ("分馆","groups","items",("branch","unique","extra","missing")),
    ]
    blocks, ledgers = [], {}
    for name,metric,rowset,fields in tables:
        columns = [{"key":f,"label":f} for f in fields]
        blocks.append({"type":"table","metric":metric,"rows":rowset,"title":name,"columns":columns,
                       "strict_row_source":True})
        ledgers[name] = {"metric":metric,"sheets":[{"sheet_name":name,"rows":rowset,
                                                   "columns":columns,"limit_unbounded":True}]}
    return {
        "data":{"adapter":"field_pool","engine":"duckdb","dataset_id":dataset.new_id(),
                "field_types":TYPES,"required_fields":list(TYPES),"row_filters":[SCOPE]},
        "metrics":{"metrics":metrics},
        "report":{"title":"合成借阅流水","heading_titles":"plain-v2",
                  "chapters":[{"id":"c","title":"借阅","sections":[{"id":"s","title":"精确核对",
                              "renderer":"table_section","metrics":["intake","groups"]}]}],
                  "outputs":{"docx":[{"key":"docx","filename":"borrowing.docx"}]}},
        "render":{"ledgers":ledgers,"ledger_filename":"borrowing.xlsx","docx":{"preset":"formal"},
                  "content_templates":{"sections":{"s":{"blocks":blocks}}}},
    }


def oracle(snap):
    from contextlib import closing

    with closing(dataset.connect(snap.path)) as db:
        db.execute("SET threads=1")
        overview = db.execute("""SELECT count(*), count(DISTINCT k), count(k)-count(DISTINCT k),
             count(*)-count(k), sum(octet_length(encode(coalesce(c3,''))))
             FROM (SELECT *, CASE WHEN trim(c2)<>'' THEN c2 END AS k FROM records""" + SQL_SCOPE + ")").fetchone()
        monthly = db.execute("""SELECT c0, count(DISTINCT k),
               count(DISTINCT (c1,k)) FILTER (WHERE k IS NOT NULL),
               count(k)-count(DISTINCT k), count(DISTINCT c3)
               FROM (SELECT *, CASE WHEN trim(c2)<>'' THEN c2 END AS k FROM records""" + SQL_SCOPE +
               ") WHERE c0 LIKE '2026-0%' GROUP BY c0 ORDER BY c0").fetchall()
        branches = db.execute("""SELECT c1, count(DISTINCT k), count(k)-count(DISTINCT k), count(*)-count(k)
               FROM (SELECT *, CASE WHEN trim(c2)<>'' THEN c2 END AS k FROM records""" + SQL_SCOPE +
               ") GROUP BY c1 ORDER BY c1").fetchall()
        return overview, monthly, branches


def verify(parent, n):
    if hasattr(os, "sched_getaffinity"):
        os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    started = time.monotonic()
    with TemporaryDirectory(prefix="dat-exact-853-", dir=parent) as name:
        root = Path(name)
        part = design()
        profile = root / "profiles" / NAME
        profile.mkdir(parents=True)
        write_profile(profile, part)
        dataset.publish_rows(profile, part["data"], TYPES, lambda: (n+7,fixture(n)), replace=False, expected=0)
        snap = dataset.current(profile,part["data"])
        expected, months, branches = oracle(snap)
        print(f"SQL rows={expected[0]} global={expected[1:4]} body_bytes={expected[4]} "
              f"monthly={months} branches={branches}", flush=True)
        api = importlib.import_module("terminator.api.app")
        api.REPO_ROOT = root
        api.PROFILES_DIR = root/"profiles"

        with TestClient(api.create_app()) as client:
            r = client.post("/api/reports/run", json={"profile":NAME})
            assert r.is_success,r.text
            job = r.json()["jobId"]
            status = {}
            while time.monotonic() - started < 220:
                status = client.get(f"/api/reports/jobs/{job}").json()
                if status["status"] not in ("queued","running"):
                    break
                time.sleep(.75)
            assert status["status"]=="done",status
            def get(filename):
                r = client.get(f"/api/reports/jobs/{job}/files/{filename}")
                assert r.is_success,r.text
                return io.BytesIO(r.content)
            wb = load_workbook(get("borrowing.xlsx"),read_only=True,data_only=True)
            assert list(wb["全局"].values)[1:] == [expected[:4]]
            assert list(wb["分月"].values)[1:3] == months
            assert list(wb["分馆"].values)[1:] == branches
            doc = Document(get("borrowing.docx"))
            assert [c.text.replace(",","") for c in doc.tables[0].rows[1].cells] == list(map(str,expected[:4]))
            assert all("private" not in p.text for p in doc.paragraphs)
        assert not list(root.rglob("terminator-exact-*"))
        print(f"PASS job={job} Word/XLSX both HTTP 200; no scratch remains; elapsed={time.monotonic()-started:.1f}s", flush=True)


def run_isolated(parent, rows):
    if shutil.disk_usage(parent).free < 1536 * MiB:
        raise SystemExit("磁盘余量不足 1.5 GiB，未运行")
    def footprint(path):
        size = 0
        for f in path.rglob("*"):
            try:
                if f.is_file():
                    size += f.stat().st_size
            except FileNotFoundError:
                continue
        return size

    with TemporaryDirectory(prefix="dat-exact-runner-853-", dir=parent) as tmp:
        root = Path(tmp)
        process = multiprocessing.get_context("spawn").Process(target=verify, args=(root, rows))
        process.start()
        deadline = time.monotonic() + 240
        peak = 0
        try:
            while process.is_alive():
                peak = max(peak, footprint(root))
                if peak > 500 * MiB or shutil.disk_usage(parent).free < 1024 * MiB:
                    raise RuntimeError(f"测试磁盘预算不足，停止本次合成运行，已使用 {peak} B")
                if time.monotonic() >= deadline:
                    raise RuntimeError("合成运行超出测试时间预算")
                process.join(.3)
            if process.exitcode != 0:
                raise RuntimeError(f"合成运行失败，子进程退出 {process.exitcode}")
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
            if process.is_alive():
                process.kill()
                process.join()
        print(f"独立监测临时盘峰值 {peak} B", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("scratch_parent", type=Path, help="existing isolated directory on a real local disk")
    cli.add_argument("--rows", type=int, default=1_000_005)
    args = cli.parse_args()
    if not 1 <= args.rows <= 1_000_020:
        cli.error("synthetic benchmark rows must be within 1..1000020")
    run_isolated(args.scratch_parent, args.rows)
