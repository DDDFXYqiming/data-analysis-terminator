from __future__ import annotations

import hashlib
import io
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest
from openpyxl import load_workbook

from terminator.data import dataset

APK = """\
from pathlib import Path
import importlib, sys, time
import uvicorn
from terminator.analysis.portable import runtime
from terminator.render import docx_report, xlsx_ledger

if __name__ == "__main__":
    root = Path(sys.argv[1])
    api = importlib.import_module("terminator.api.app")
    api.REPO_ROOT, api.PROFILES_DIR = root, root / "profiles"
    def observed(kind, original):
        def wrapper(*a, **kw):
            with (root / "reads.log").open("a") as stream:
                stream.write(kind + "\\n")
            return original(*a, **kw)
        return wrapper
    runtime.record_pages = observed("scan", runtime.record_pages)
    docx_report.render_all_docx = observed("word", docx_report.render_all_docx)
    write = xlsx_ledger.render_all_ledger
    def before_excel(*a, **kw):
        (root / "excel").touch()
        while (root / "hold").exists():
            time.sleep(.05)
        return write(*a, **kw)
    xlsx_ledger.render_all_ledger = before_excel
    uvicorn.run(api.create_app(), host="127.0.0.1", port=int(sys.argv[2]), log_level="warning")
"""


def eventually(call, timeout=35):
    stop = time.monotonic() + timeout
    while time.monotonic() < stop:
        if value := call():
            return value
        time.sleep(.075)
    raise TimeoutError("synthetic report acceptance did not reach its checkpoint")


def chart_fixture(root):
    profile = root / "profiles" / "synthetic_resume"
    profile.mkdir(parents=True)
    fields = {"period": "keyword", "branch": "keyword", "ledger_id": "keyword", "note": "text"}
    data = {"engine": "duckdb", "adapter": "field_pool", "dataset_id": dataset.new_id(),
            "field_types": fields, "required_fields": list(fields)}
    columns = [{"key": k, "label": k} for k in ("observed_rows", "global_distinct_ids")]
    cfg = {
        "data": data,
        "metrics": {"metrics": [
            {"id": "intake", "module": "duplicate_groups", "record_field": "ledger_id", "content_field": "note",
             "province_field": "branch", "duplicate_intake_month_field": "period", "duplicate_intake_audit": True},
            {"id": "counts", "module": "aggregate", "dimensions": [{"key": "branch", "field": "branch"}],
             "measures": [{"key": "n", "op": "count"}]},
        ]},
        "report": {"title": "Synthetic report recovery", "chapters": [{"id": "c", "title": "Synthetic facts", "sections": [
            {"id": "s", "title": "Summary", "renderer": "table_section", "metrics": ["intake", "counts"]}]}],
            "outputs": {"docx": [{"key": "docx", "filename": "test.docx"}],
                        "html": [{"key": "html", "filename": "test.html"}]}},
        "render": {"docx": {"preset": "formal"}, "ledger_filename": "test.xlsx",
            "ledgers": {"intake": {"metric": "intake", "sheets": [
                {"sheet_name": "核对", "rows": "intake_summary_rows", "columns": columns}]}},
            "content_templates": {"sections": {"s": {"blocks": [
                {"type": "table", "title": "Intake", "metric": "intake", "rows": "intake_summary_rows",
                 "columns": columns, "strict_row_source": True},
                {"type": "chart", "chart_type": "bar", "title": "Synthetic intake by site", "metric": "counts",
                 "rows": "items", "label": "branch", "value": "n"},
            ]}}}},
    }
    for name, part in cfg.items():
        (profile / (name + ".json")).write_text(json.dumps(part, ensure_ascii=False), encoding="utf-8")
    rows = 60_000
    dataset.publish_rows(profile, data, fields, lambda: (rows, (
        {"period": "2026-02", "branch": chr(65 + i % 3), "ledger_id": str(i % 997), "note": "synthetic"}
        for i in range(rows)
    )), replace=False, expected=0)
    return profile


@pytest.mark.skipif(sys.platform != "linux", reason="exercises isolated Linux service subprocess restart")
def test_formal_report_restarts_without_rescanning_or_redrawing(tmp_path):
    profile = chart_fixture(tmp_path)
    server = tmp_path / "test_service.py"
    server.write_text(APK, encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    repo = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(repo / "src"), os.environ.get("PYTHONPATH", ""))),
           "PYTHONDONTWRITEBYTECODE": "1"}
    live = None
    marker, hold = tmp_path / "excel", tmp_path / "hold"
    calls = tmp_path / "reads.log"

    def restart():
        nonlocal live
        if live is not None:
            live.kill()  # only this test's owned server; no application cleanup runs
            live.wait(timeout=10)
        with (tmp_path / "service.log").open("ab") as log:
            live = subprocess.Popen([sys.executable, str(server), str(tmp_path), str(port)],
                                    cwd=repo, env=env, stdout=log, stderr=log)
        def ready():
            if live.poll() is not None:
                raise RuntimeError((tmp_path / "service.log").read_text(encoding="utf-8", errors="replace"))
            try:
                return httpx.get(url + "/api/health", timeout=0.5, trust_env=False).status_code == 200
            except httpx.HTTPError:
                return False
        eventually(ready, 20)

    def launch(client):
        response = client.post("/api/reports/run", json={"profile": profile.name})
        assert response.status_code == 200, response.text
        return response.json()["jobId"]

    def workbook(client, ident):
        response = client.get(f"/api/reports/jobs/{ident}/files/test.xlsx")
        assert response.status_code == 200, response.text
        excel = load_workbook(io.BytesIO(response.content), read_only=True, data_only=True)
        try:
            return list(excel["核对"].values)
        finally:
            excel.close()

    def read_job(client, ident):
        return client.get(f"/api/reports/jobs/{ident}").json()

    try:
        restart()
        timeout = httpx.Timeout(10.0)
        with httpx.Client(base_url=url, timeout=timeout, trust_env=False) as owner, \
             httpx.Client(base_url=url, timeout=timeout, trust_env=False) as outsider:
            hold.touch()
            old = launch(owner)
            eventually(marker.exists)
            before = calls.read_text().splitlines()
            assert before.count("scan") and before.count("word") == 1
            private = tmp_path / "data" / "report-resume" / old
            original_word = (private / "files" / "docx" / "test.docx").read_bytes()
            original_html = (private / "files" / "html" / "test.html").read_bytes()
            assert b'src="data:image/png;base64,' in original_html
            with ZipFile(io.BytesIO(original_word)) as word:
                assert any(name.startswith("word/media/") for name in word.namelist())
            assert read_job(owner, old)["status"] == "running"
            assert not list((tmp_path / "outputs").glob("report_*"))

            restart()
            state = read_job(owner, old)
            assert state["status"] == "interrupted" and state["canResume"], state
            assert state["completedStages"] == ["metrics", "narrative", "markdown", "html", "docx"]
            assert outsider.get(f"/api/reports/jobs/{old}").status_code == 404
            assert outsider.post(f"/api/reports/jobs/{old}/resume", json={"mode":"continue"}).status_code == 404
            assert owner.get(f"/api/reports/jobs/{old}/files/test.docx").status_code == 404
            resumed = owner.post(f"/api/reports/jobs/{old}/resume", json={"mode":"continue"})
            assert resumed.status_code == 200, resumed.text
            assert resumed.json()["id"] == old
            assert owner.post(f"/api/reports/jobs/{old}/resume", json={"mode":"continue"}).status_code == 409
            hold.unlink()

            eventually(lambda: read_job(owner, old)["status"] == "done")
            assert calls.read_text().splitlines() == before
            output = owner.get(f"/api/reports/jobs/{old}/files/test.docx").content
            assert hashlib.sha256(output).digest() == hashlib.sha256(original_word).digest()
            html = owner.get(f"/api/reports/jobs/{old}/files/test.html")
            assert html.status_code == 200 and html.content == original_html
            assert (60_000, 997) in workbook(owner, old)
            print(f"resumed {old}: scan and Word-phase counts unchanged ({before}), embedded chart bytes preserved")

            # A successful ordinary run leaves an existing reusable statistics receipt.
            from terminator.data.revisions import storage

            baseline = launch(owner)
            eventually(lambda: read_job(owner, baseline)["status"] == "done")
            eventually((storage(profile) / "preview.json").is_file)
            marker.unlink()
            hold.touch()
            abandoned = launch(owner)
            eventually(marker.exists)
            restart()
            recorded_path = profile / "report.json"
            previous = recorded_path.read_bytes()
            stamp = recorded_path.stat()
            recorded_path.write_bytes(previous + b"\n")
            assert owner.post(f"/api/reports/jobs/{abandoned}/resume", json={"mode":"continue"}).status_code == 409
            recorded_path.write_bytes(previous)
            os.utime(recorded_path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

            rounds_before_restart = calls.read_text().splitlines()
            hold.unlink()
            restarted = owner.post(f"/api/reports/jobs/{abandoned}/resume", json={"mode":"restart"})
            assert restarted.status_code == 200, restarted.text
            new = restarted.json()["id"]
            assert new != abandoned
            assert not (tmp_path / "data" / "report-resume" / abandoned).exists()
            eventually(lambda: read_job(owner, new)["status"] == "done")
            after = calls.read_text().splitlines()
            assert after.count("scan") == rounds_before_restart.count("scan") + 1
            assert after.count("word") == rounds_before_restart.count("word") + 1
            assert (60_000, 997) in workbook(owner, new)
            assert not list((tmp_path / "outputs").glob(f"report_*-{abandoned}"))
            assert len(list((tmp_path / "outputs").glob("report_*"))) == 3
            print(f"fresh {new}: real read and Word rendering despite existing complete cache; old receipt {abandoned} removed")

            # Neither a published job nor an explicitly stopped job can become a restart candidate.
            eventually(lambda: not (tmp_path / "data" / "report-resume" / old).exists())
            assert not read_job(owner, old).get("canResume", False)
            assert owner.post(f"/api/reports/jobs/{old}/resume", json={"mode":"continue"}).status_code == 404
            marker.unlink()
            hold.touch()
            stopped = launch(owner)
            eventually(marker.exists)
            reply = owner.post(f"/api/reports/jobs/{stopped}/cancel")
            assert reply.status_code == 200 and reply.json()["status"] == "cancelling"
            hold.unlink()
            eventually(lambda: read_job(owner, stopped)["status"] == "cancelled")
            eventually(lambda: not (tmp_path / "data" / "report-resume" / stopped).exists())
            assert not read_job(owner, stopped).get("canResume", False)
            assert owner.post(f"/api/reports/jobs/{stopped}/resume", json={"mode":"continue"}).status_code == 404
            [published] = (tmp_path / "outputs").glob(f"report_*-{old}")
            history = owner.get(f"/api/reports/history/{published.name}/files", params={"path": "docx/test.docx"})
            assert history.status_code == 200 and history.content == original_word
    finally:
        hold.unlink(missing_ok=True)
        if live is not None:
            live.terminate()
            try:
                live.wait(timeout=5)
            except subprocess.TimeoutExpired:
                live.kill()
                live.wait(timeout=5)



def test_unproven_source_offers_restart_but_not_resume(tmp_path, monkeypatch):
    import importlib
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from terminator import report_resume
    from terminator.api.report_jobs import Owner

    api = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(api, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr(api, "_jobs", {})
    owner, cookie = Owner.create(SimpleNamespace(scope={}))
    ident = "e" * 12
    receipt = report_resume.Journal(tmp_path, ident)
    receipt.create({"profile": "synthetic_unproven", "createdAt": 1, "_reportOwner": owner,
                    "_reportSourceScope": "unproven-scope"}, None, None, None)
    receipt.close()
    with TestClient(api.create_app()) as client:
        client.cookies.set(Owner.cookie(ident), cookie)
        response = client.get(f"/api/reports/jobs/{ident}")
        assert response.status_code == 200
        state = response.json()
        assert state["status"] == "interrupted" and not state["canResume"]
        assert not state["completedStages"] and "重新开始" in state["resumeReason"]
        assert client.post(f"/api/reports/jobs/{ident}/resume", json={"mode": "continue"}).status_code == 409



def test_private_journal_never_admits_partial_or_tampered_stage(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from terminator import report_resume

    job = {"profile": "synthetic", "createdAt": 1,
           "_reportOwner": SimpleNamespace(signature="only-hash", principal=None), "_reportSourceScope": "scope"}
    writer = report_resume.Journal(tmp_path, "f" * 12)
    try:
        writer.create(job, None, None, "saved-proof")
        with pytest.raises(report_resume.Busy):
            report_resume.Journal(tmp_path, "f" * 12).try_lease()
        writer.writer("metrics", {"results": {"m": {"count": 28}}})
        assert writer.peek()["stages"] == ["metrics"]
        monkeypatch.setattr(report_resume, "MAX_JSON", 100)
        writer.writer("narrative", {"values": {"text": "a" * 200}})
        assert writer.meta["stages"] == ["metrics"]
        (writer.path / "metrics.json").write_bytes(b"invalid checksum" + bytes((10,)) + b"{}")
        with pytest.raises(report_resume.ReceiptError, match="校验"):
            writer.verify()
    finally:
        writer.discard()



def test_force_recompute_keeps_native_archive_gate_without_loading_old_facts(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from fastapi import HTTPException
    from terminator import agent_core
    from terminator.api import profile_sources
    from terminator.report_es_archive import Grant

    grant = Grant.model_validate({
        "index": "synthetic-orders", "index_uuid": "x" * 22, "metric": "orders", "month": "2026-02",
        "order_field": "order_id", "date_field": "month", "status_field": "state", "flag_field": "flag",
        "cancelled": "removed", "complaint": "yes", "row_filters": [{"field": "site","op": "eq","value": "A"}],
        "retention_hours": 2, "max_rows": 100, "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    })
    flags = {"conversion_object_field": "order_id", "conversion_month_field": "month", "base_field": "state",
             "base_op": "ne", "base_value": "removed", "conversion_field": "flag", "conversion_op": "eq",
             "conversion_value": "yes"}
    data = {"engine": "elasticsearch", "es_index": grant.index, "date_field": "month", "target_month": grant.month,
            "field_types": {"order_id": "keyword", "month": "date", "state": "keyword", "flag": "keyword"},
            "row_filters": grant.row_filters}
    note = SimpleNamespace(grant=grant)
    agent = agent_core.TerminatorAgent()
    agent.es = object()
    agent.archive_order_capture = note
    profile = {"_dir": tmp_path, "data": data, "metrics": {"metrics":[{"id": "orders","module":"object_conversion",**flags}]},
               "report": {"title": "Synthetic receipts", "chapters": []}}
    monkeypatch.setattr(agent_core, "read_profile", lambda _: profile)
    observed = []

    def no_cache(*a, **kw):
        raise AssertionError("restarting must not read a previous statistics receipt")

    def execute(*a, **kw):
        observed.append(a[3])
        return {}

    monkeypatch.setattr(agent, "_metric_reuse", no_cache)
    monkeypatch.setattr(agent_core, "execute_metrics", execute)
    agent.analyze(profile_path=str(tmp_path), checkpoint_for_render=True, force_recompute=True)
    assert observed[-1]["archive_order_capture"] is note and observed[-1]["_verified_preview"] is None

    data["row_filters"] = [{"field": "site","op": "eq","value": "wrong-site"}]
    agent.analyze(profile_path=str(tmp_path), checkpoint_for_render=True, force_recompute=True)
    assert "archive_order_capture" not in observed[-1]

    data["connected_read_only"] = True
    from terminator.config import settings

    # Deployment permit still names this concrete index; its live read grant has been revoked.
    monkeypatch.setattr(settings, "get_settings", lambda: agent.settings.model_copy(
        update={"es_profile_bind_index": grant.index}))
    def revoke(source, client):
        assert source is data and client is agent.es
        raise HTTPException(403, "synthetic revoked read grant")

    monkeypatch.setattr(profile_sources, "verify_saved_source", revoke)
    with pytest.raises(HTTPException, match="synthetic revoked"):
        agent.analyze(profile_path=str(tmp_path), checkpoint_for_render=True, force_recompute=True)
    assert len(observed) == 2


def test_html_journal_refuses_unsealed_image_but_not_a_citation(tmp_path):
    from types import SimpleNamespace
    from terminator.report_resume import Journal

    job = {"profile": "synthetic", "createdAt": 1,
           "_reportOwner": SimpleNamespace(signature="only-hash", principal=None), "_reportSourceScope": "scope"}
    out = tmp_path / "staging"
    (out / "html").mkdir(parents=True)
    doc = out / "html" / "report.html"
    positive = '<img src="data:image/png;base64,eA=="><a href="./widget-reference">引用资料</a>'
    for suffix, content, sealed in [("a", positive, True), ("b", '<img src="./outside-chart.png">', False)]:
        writer = Journal(tmp_path, suffix * 12)
        try:
            writer.create(job, None, None, "synthetic")
            for stage in ("metrics", "narrative"):
                writer.writer(stage, {})
            writer.seal_files("markdown", {}, out, {})
            doc.write_text(content, encoding="utf-8")
            writer.seal_files("html", {"main": doc}, out, {})
            assert ("html" in writer.peek()["stages"]) is sealed
            if sealed:
                writer.verify()
        finally:
            writer.discard()
