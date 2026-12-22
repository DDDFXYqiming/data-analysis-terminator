from __future__ import annotations

import hashlib
import importlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.data import dataset
from terminator.data.revisions import storage
from terminator.progress import PreviewCancelled, cleanup_observer, job_stop_checkpoint

API = importlib.import_module("terminator.api.app")
ACTIVE = {"queued", "running", "cancelling"}
FIELDS = {"period": "keyword", "branch": "keyword", "ledger_id": "keyword", "note": "text"}


def seed(root, name, *, rows=301, distinct=5):
    target = root / "profiles" / name
    target.mkdir(parents=True)
    data = {"engine": "duckdb", "adapter": "field_pool", "dataset_id": dataset.new_id(),
            "field_types": FIELDS, "required_fields": list(FIELDS)}
    columns = [{"key": f, "label": f} for f in ("observed_rows", "global_distinct_ids")]
    block = {"type": "table", "title": "核对", "metric": "intake", "rows": "intake_summary_rows",
             "columns": columns, "strict_row_source": True}
    cfg = {
        "data": data,
        "metrics": {"metrics": [{"id": "intake", "module": "duplicate_groups", "record_field": "ledger_id",
                                  "content_field": "note", "province_field": "branch",
                                  "duplicate_intake_month_field": "period", "duplicate_intake_audit": True}]},
        "report": {"title": "合成报告停止验证", "chapters": [{"id": "c", "title": "第一章", "sections": [
            {"id": "s", "title": "核对", "renderer": "table_section", "metrics": ["intake"]}]}],
            "outputs": {"docx": [{"key": "docx", "filename": "test.docx"}]}},
        "render": {"ledger_filename": "test.xlsx", "ledgers": {"intake": {"metric": "intake", "sheets": [
            {"sheet_name": "核对", "rows": "intake_summary_rows", "columns": columns}]}},
            "content_templates": {"sections": {"s": {"blocks": [block]}}}},
    }
    for part, value in cfg.items():
        (target / f"{part}.json").write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    dataset.publish_rows(target, data, FIELDS, lambda: (rows, (
        {"period": "2026-02", "branch": "a", "ledger_id": str(i % distinct), "note": "合成值"} for i in range(rows)
    )), replace=False, expected=0)
    return target


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(API, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr(API, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(API, "_jobs", {})
    with ThreadPoolExecutor(max_workers=2) as executor:
        monkeypatch.setattr(API, "_execd", executor)
        yield API.create_app()
    API.clear_profile_caches()


def start(client, name):
    answer = client.post("/api/reports/run", json={"profile": name})
    assert answer.status_code == 200, answer.text
    ident = answer.json()["jobId"]
    cookie = answer.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and f"Path=/api/reports/jobs/{ident}" in cookie
    assert ident in cookie and set(answer.json()) == {"jobId"}
    return ident


def job(client, ident):
    state = client.get(f"/api/reports/jobs/{ident}")
    assert state.status_code == 200, state.text
    return state.json()


def stop(client, ident):
    return client.post(f"/api/reports/jobs/{ident}/cancel")


def finish(client, ident):
    for _ in range(350):
        j = job(client, ident)
        if j["status"] not in ACTIVE:
            return j
        time.sleep(0.025)
    raise AssertionError(j)


def download(client, ident, name):
    data = client.get(f"/api/reports/jobs/{ident}/files/{name}")
    assert data.status_code == 200, data.text[:100]
    return data.content


def test_queue_owner_revoke_repeat_and_operation_cookie(app, tmp_path, monkeypatch):
    target = seed(tmp_path, "queue")
    calls = []
    monkeypatch.setattr(API, "_execd", type("Queued", (), {"submit": staticmethod(calls.append)})())
    with TestClient(app) as own, TestClient(app) as other:
        j = start(own, "queue")
        assert job(own, j)["canCancel"]
        assert not job(other, j)["canCancel"]
        assert stop(other, j).status_code == 404
        from terminator.api import profile_sources
        verify = profile_sources.verify_saved_source

        def revoke(*args, **kwargs):
            raise HTTPException(403, "synthetic revoked grant")

        monkeypatch.setattr(profile_sources, "verify_saved_source", revoke)
        assert stop(own, j).status_code == 403
        assert job(own, j)["status"] == "queued"
        monkeypatch.setattr(profile_sources, "verify_saved_source", verify)
        source = target / "data.json"
        original = source.read_bytes()
        source.write_text(json.dumps({**json.loads(original), "target_month": "2026-03"}), encoding="utf-8")
        assert stop(own, j).status_code == 403
        source.write_bytes(original)
        stopped = stop(own, j).json()
        assert stopped["status"] == "cancelled" and stopped == stop(own, j).json()
        calls.pop()()
        assert not (tmp_path / "outputs").exists()

        spec = {"kind": "generate", "profile": target.name, "revision": API._operation_version(target),
                "requestId": uuid4().hex}
        ticket = own.post("/api/operations/review", json=spec).json()
        confirmed = own.post(f"/api/operations/{ticket['id']}/confirm",
                             data={"proof": ticket["proof"], "request": json.dumps(spec)})
        assert confirmed.status_code == 200, confirmed.text
        other_id = confirmed.json()["result"]["jobId"]
        assert "HttpOnly" in confirmed.headers["set-cookie"]
        assert stop(other, other_id).status_code == 404
        assert stop(own, other_id).json()["status"] == "cancelled"
        calls.pop()()
        receipt = own.get(f"/api/operations/{ticket['id']}").json()
        assert receipt["result"]["reportStatus"] == "cancelled"


@pytest.mark.parametrize("pause_at", ["page", "reduce", "export", "manifest", "cleanup_failure"])
def test_formal_stop_retains_prior_output_and_releases_own_work(app, tmp_path, monkeypatch, pause_at):
    own = seed(tmp_path, "stopcase", rows=2750, distinct=2750) if pause_at == "reduce" else seed(tmp_path, "stopcase")
    sibling = seed(tmp_path, "sibling")
    from terminator.analysis.metrics import execution
    from terminator.render import xlsx_ledger
    from terminator import report_history

    reached, release = Event(), Event()

    def pause():
        reached.set()
        assert release.wait(12), "test did not release the paused operation"

    with TestClient(app) as client:
        baseline = start(client, sibling.name)
        assert finish(client, baseline)["status"] == "done"
        original = download(client, baseline, "test.xlsx")
        original_hash = hashlib.sha256(original).hexdigest()
        workbook = load_workbook(BytesIO(original), read_only=True, data_only=True)
        try:
            assert (301, 5) in list(workbook["核对"].values)
        finally:
            workbook.close()

        with monkeypatch.context() as mp:
            if pause_at == "reduce":
                from terminator.analysis.portable.exact_keys import ExactKeys
                totals = ExactKeys.totals

                def waiting(keys):
                    if reached.is_set():
                        yield from totals(keys)
                        return
                    check = job_stop_checkpoint.get()
                    count = 0

                    def inside_sql():
                        nonlocal count
                        count += 1
                        if count == 2:  # first call is outside SQL; this check comes from SQLite
                            pause()
                        check()

                    token = job_stop_checkpoint.set(inside_sql)
                    try:
                        yield from totals(keys)
                    finally:
                        job_stop_checkpoint.reset(token)

                mp.setattr(ExactKeys, "totals", waiting)
            elif pause_at in ("page", "cleanup_failure"):
                emit = execution.emit

                def observed(cb, stage, done=0, total=0, message=""):
                    emit(cb, stage, done, total, message)
                    if cb is not None and "正在处理当前页" in message and not reached.is_set():
                        pause()
                        if pause_at == "cleanup_failure":
                            cleanup_observer.get()("ES PIT", "TimeoutError")
                        emit(cb, stage, done, total, message)

                mp.setattr(execution, "emit", observed)
            elif pause_at == "export":
                write = xlsx_ledger.render_all_ledger

                def writer(*args, **kwargs):
                    files = write(*args, **kwargs)
                    if not reached.is_set():
                        pause()
                    return files

                mp.setattr(xlsx_ledger, "render_all_ledger", writer)
            else:
                manifest = report_history.write_manifest

                def finish_manifest(*args, **kwargs):
                    result = manifest(*args, **kwargs)
                    if not reached.is_set():
                        pause()
                    return result

                mp.setattr(report_history, "write_manifest", finish_manifest)

            ident = start(client, own.name)
            try:
                assert reached.wait(12), job(client, ident)
                assert not job(client, ident)["outputs"]
                assert job(client, ident)["canCancel"]
                second = start(client, sibling.name)
                pending = stop(client, ident).json()
                assert pending["status"] == "cancelling" and pending["stage"]
                assert stop(client, ident).json()["status"] == "cancelling"
                assert not list((tmp_path / "outputs").glob(f"report_*-{ident}"))
            finally:
                release.set()
            stopped = finish(client, ident)
            assert finish(client, second)["status"] == "done"
            if pause_at == "cleanup_failure":
                assert stopped["status"] == "error" and "清理尚未完成" in stopped["error"]
                assert "ES PIT (TimeoutError)" in stopped["error"]
            else:
                assert stopped["status"] == "cancelled" and stopped["error"] is None
            assert stopped["finishedAt"] >= stopped["stopRequestedAt"]
            assert not stopped["outputs"] and not list((tmp_path / "outputs").glob(f"report_*-{ident}"))
            assert not list((tmp_path / "outputs" / ".report-writing").iterdir())
            assert not (storage(own) / "preview.json").exists()
            assert not list(tmp_path.rglob("keys.sqlite3"))
            assert client.get(f"/api/reports/jobs/{ident}/files/test.xlsx").status_code == 404
            assert not client.get("/api/reports/history", params={"profile": own.name}).json()["entries"]
            assert hashlib.sha256(download(client, baseline, "test.xlsx")).hexdigest() == original_hash
            observed = stop(client, second).json()
            assert observed["status"] == "done" and len(observed["outputs"]) == 2
            print(f"{pause_at}: {stopped['status']} after {stopped['finishedAt'] - stopped['stopRequestedAt']:.3f}s; "
                  f"completed alongside {second}, retained {baseline}")
        next_job = start(client, own.name)
        assert finish(client, next_job)["status"] == "done"
        assert download(client, next_job, "test.docx")




def test_sqlite_interrupted_merge_restores_handler_and_keeps_real_sql_errors(tmp_path):
    import sqlite3

    from terminator.analysis.portable.exact_keys import ExactKeys

    checkpoints = 0
    def stop_inside_sql():
        nonlocal checkpoints
        checkpoints += 1
        if checkpoints > 1:
            raise PreviewCancelled("synthetic SQLite cancellation")

    with ExactKeys(root=tmp_path) as keys:
        keys.add((0,0, str(i).encode(),1) for i in range(2750))
        token = job_stop_checkpoint.set(stop_inside_sql)
        try:
            with pytest.raises(PreviewCancelled, match="synthetic SQLite cancellation"):
                list(keys.totals())
        finally:
            job_stop_checkpoint.reset(token)
        assert checkpoints == 2
        assert keys.db.execute("SELECT SUM(LENGTH(value) + n) FROM keys").fetchone()[0] > 2750
        assert checkpoints == 2  # no stale SQLite callback
        assert list(keys.totals()) == [(0, 0, 2750, 2750, 0)]
        keys.db.execute("DROP TABLE keys")
        token = job_stop_checkpoint.set(lambda: None)
        try:
            with pytest.raises(ValueError, match="未返回部分结果") as error:
                list(keys.totals())
            assert isinstance(error.value.__cause__, sqlite3.OperationalError)
            assert "no such table" in str(error.value.__cause__)
        finally:
            job_stop_checkpoint.reset(token)


def test_excel_write_checks_between_real_cell_chunks(monkeypatch):
    from openpyxl import Workbook
    from terminator.render import xlsx_ledger

    original = xlsx_ledger.write_excel_row
    rows_written = []

    def write(sheet, index, row):
        rows_written.append(index)
        original(sheet, index, row)

    monkeypatch.setattr(xlsx_ledger, "write_excel_row", write)
    workbook = Workbook()
    def stop_after_chunk():
        if len(rows_written) > 250:
            raise PreviewCancelled("synthetic bounded workbook cancellation")

    token = job_stop_checkpoint.set(stop_after_chunk)
    try:
        with pytest.raises(PreviewCancelled, match="bounded workbook"):
            xlsx_ledger._write_rows(workbook.active, ["ink"], [[n] for n in range(600)], {}, "metric")
    finally:
        job_stop_checkpoint.reset(token)
    assert rows_written == list(range(1, 258))  # one header and 256 body rows
    assert workbook.active.max_row == 257

def test_authenticated_identity_must_match_even_with_same_browser_cookie():
    from types import SimpleNamespace
    from starlette.authentication import SimpleUser
    from terminator.api.report_jobs import Owner

    browser = {}
    def request(user):
        return SimpleNamespace(scope={"user": user}, cookies=browser)

    owner, cookie = Owner.create(request(SimpleUser("creator")))
    browser[Owner.cookie("synthetic")] = cookie
    assert owner.matches(request(SimpleUser("creator")), "synthetic")
    assert not owner.matches(request(SimpleUser("different-account")), "synthetic")
    assert not owner.matches(request(None), "synthetic")
    anonymous_identity = SimpleNamespace(is_authenticated=True, display_name="Only a display label")
    unverified, cookie = Owner.create(request(anonymous_identity))
    browser[Owner.cookie("synthetic")] = cookie
    assert not unverified.matches(request(anonymous_identity), "synthetic")
