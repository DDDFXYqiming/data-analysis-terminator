from concurrent.futures import ThreadPoolExecutor
import importlib
from pathlib import Path
from threading import Barrier
import time

from fastapi.testclient import TestClient

from terminator.report_history import read_manifest


def test_formal_same_second_jobs_never_share_files_or_history(tmp_path, monkeypatch):
    from terminator import output_naming
    from terminator.agent_core import TerminatorAgent

    api = importlib.import_module("terminator.api.app")
    root = tmp_path / "profiles"
    root.mkdir()
    monkeypatch.setattr(api, "PROFILES_DIR", root)
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(api, "_jobs", {})
    fixed_name = "report_20260625_123456"
    monkeypatch.setattr(output_naming, "build_output_path", lambda directory: Path(directory) / fixed_name)

    old_directory = tmp_path / "outputs" / fixed_name / "html"
    old_directory.mkdir(parents=True)
    old = old_directory / "original.html"
    old.write_bytes(b"<p>previously saved report</p>")

    real_generate = TerminatorAgent.generate_report
    arrivals = []
    simultaneous = Barrier(2)

    def generate(agent, out, *args, **kwargs):
        arrivals.append(out)
        if len(arrivals) <= 2:
            simultaneous.wait(timeout=15)
        return real_generate(agent, out, *args, **kwargs)

    monkeypatch.setattr(TerminatorAgent, "generate_report", generate)

    with TestClient(api.create_app()) as client:
        names = ("archive_a", "archive_b")
        for name, value in zip(names, (17.25, 29.75), strict=True):
            fields = [{"name": "amount", "type": "number"}]
            created = client.post("/api/profiles", json={
                "fields": fields, "name": name, "engine": "duckdb",
                "analysis": {"amount_field": "amount"},
            })
            assert created.is_success, created.text
            sent = client.post(f"/api/profiles/{name}/import",
                               files={"file": ("data.csv", f"amount\n{value}\n".encode())})
            assert sent.is_success, sent.text
            saved = client.get(f"/api/profiles/{name}").json()
            report = saved["parts"]["report"]
            report["outputs"]["html"] = [{"key": "html", "filename": "same.html"}]
            assert client.put(f"/api/profiles/{name}", json={"parts": {"report": report}}).is_success

        with ThreadPoolExecutor(max_workers=2) as runner:
            requests = list(runner.map(lambda n: client.post("/api/reports/run", json={"profile": n}), names))
        assert all(r.is_success for r in requests), [r.text for r in requests]
        jobs = [r.json()["jobId"] for r in requests]

        for job, profile, value in zip(jobs, names, (b"17.25", b"29.75"), strict=True):
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                status = client.get(f"/api/reports/jobs/{job}").json()
                if status["status"] in {"done", "error"}:
                    break
                time.sleep(0.025)
            assert status["status"] == "done", status
            artifact = client.get(f"/api/reports/jobs/{job}/files/same.html")
            assert artifact.is_success and value in artifact.content
            archive = f"{fixed_name}-{job}"
            registered = read_manifest(tmp_path / "outputs" / archive)
            assert registered["job_id"] == job and registered["profile"] == profile
            entries = client.get("/api/reports/history", params={"profile": profile}).json()["entries"]
            assert [item["name"] for item in entries] == [archive]
        assert len(set(arrivals)) == 2
        assert old.read_bytes() == b"<p>previously saved report</p>"
        legacy_files = client.get(f"/api/reports/history/{fixed_name}/list")
        assert legacy_files.is_success and "original.html" in legacy_files.text
        legacy_download = client.get(f"/api/reports/history/{fixed_name}/files",
                                     params={"path": "html/original.html"})
        assert legacy_download.is_success and legacy_download.content == old.read_bytes()

        # Replay the exact directory allocation directly; the second attempt may
        # fail, but must never replace its manifest or re-enter the renderer.
        before = (tmp_path / "outputs" / f"{fixed_name}-{jobs[0]}" / "manifest.json").read_bytes()
        api._run_report_job(jobs[0], str(root / names[0]), None, None)
        rejected = client.get(f"/api/reports/jobs/{jobs[0]}").json()
        assert rejected["status"] == "error" and "未覆盖原成品" in rejected["error"]
        assert len(arrivals) == 2
        assert (tmp_path / "outputs" / f"{fixed_name}-{jobs[0]}" / "manifest.json").read_bytes() == before
