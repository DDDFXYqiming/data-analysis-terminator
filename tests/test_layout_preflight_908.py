from collections import Counter
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import importlib
import json
from pathlib import Path
import time
from urllib.parse import quote
from zipfile import ZipFile

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from scripts.seed_word_charts_888 import parts, seed
from terminator.config.profile import read_profile
from terminator.data import dataset
from terminator.render.config_validation import has_word_output, render_issues, validate_render


BLOCK_PATH = "render.content_templates.sections.s2.blocks[7].word_pagination"


def cards(cfg, section="s2"):
    return cfg["render"]["content_templates"]["sections"][section]["blocks"]


def zipped(cfg):
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for section, value in cfg.items():
            archive.writestr(f"portable/{section}.json", json.dumps(value, ensure_ascii=False))
    return [("files", ("portable.zip", stream.getvalue(), "application/zip"))]


def inspect_package(client, name, files):
    result = client.post("/api/profile-import/check", data={"name": name}, files=files)
    assert result.status_code == 200, result.text
    return result.json()


def submit_package(client, result, files):
    return client.post("/api/profile-import/commit", files=files,
                       data={"name": result["requestedName"], "checked_name": result["name"],
                             "digest": result["digest"], "reviewed_source": "true"})


def test_unknown_fields_and_nested_figure_point_to_the_actual_block():
    base = parts()
    block = cards(base)[-1]
    block["word_pagination"] = {"unexpected": True}
    issues = list(render_issues(base["render"]))
    assert len(issues) == 1 and issues[0].path == BLOCK_PATH
    assert "局部分页位置" in issues[0].message

    base = parts()
    parallel = {"type": "row", "blocks": [cards(base)[-1], {"type": "text", "text": "Nearby"}]}
    cards(base)[-1] = parallel
    issues = list(render_issues(base["render"]))
    path = BLOCK_PATH.replace(".word_pagination", ".blocks[0].word_pagination")
    assert len(issues) == 1 and issues[0].path == path
    assert "并排" in issues[0].message and "拆成独立内容块" in issues[0].fix


def test_unused_word_controls_do_not_block_running_an_existing_html_only_profile():
    base = parts()
    cards(base)[-1]["chart_type"] = "pie"
    assert has_word_output(base)
    assert list(render_issues(base["render"], check_word=has_word_output(base)))
    del base["report"]["outputs"]["docx"]
    assert not has_word_output(base)
    validate_render(base["render"], check_word=has_word_output(base))
    # An explicitly saved/ported layout still has to be valid if Word is later enabled.
    with pytest.raises(ValueError, match="caption.keep_next"):
        validate_render(base["render"])


@pytest.mark.parametrize("piece", ("number_display", "rank_window"))
def test_other_supported_static_checks_are_reported_through_each_admission_path(tmp_path, monkeypatch, piece):
    cfg = parts()
    if piece == "number_display":
        cfg["render"][piece] = {"global": {"digits": 7}}
    else:
        cards(cfg).append({"type": "table", "metric": "tall", "rows": "items",
                           "columns": [{"key": "device"}, {"key": "n"}], "table_rank_window": {"start": 0}})
    kind = "invalid_number_display" if piece == "number_display" else "invalid_rank_window"
    issues = list(render_issues(cfg["render"]))
    assert kind in [f.kind for f in issues]
    with pytest.raises(ValueError):
        validate_render(cfg["render"])

    app = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(app, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    monkeypatch.setenv("ENABLE_SCHEDULE", "false")
    good = parts()
    with TestClient(app.create_app()) as client:
        bad = zipped(cfg)
        report = inspect_package(client, "rejected", bad)
        assert any(x["level"] == "error" and x["location"] == issues[0].path for x in report["findings"]), report
        assert submit_package(client, report, bad).status_code == 422
        files = zipped(good)
        accepted = inspect_package(client, "edited", files)
        assert submit_package(client, accepted, files).status_code == 201, accepted
        target = tmp_path / "profiles" / accepted["name"]
        render_path = next(target.glob("render.*"))
        old = render_path.read_bytes()
        response = client.put(f"/api/profiles/{accepted['name']}", json={"parts": {"render": cfg["render"]}})
        assert response.status_code == 400, response.text
        assert render_path.read_bytes() == old
        render_path.write_text(json.dumps(cfg["render"], ensure_ascii=False), encoding="utf-8")
        pre = client.get(f"/api/profiles/{accepted['name']}/metric-check").raise_for_status().json()
        assert pre["status"] == "blocked" and pre["findings"][0]["kind"] == kind, pre
        response = client.post("/api/reports/run", json={"profile": accepted["name"]})
        assert response.status_code == 400 and issues[0].path in response.text, response.text


def fetch_report(client, profile):
    result = client.post("/api/reports/run", json={"profile": profile})
    assert result.status_code == 200, result.text
    job = result.json()["jobId"]
    for _ in range(240):
        status = client.get(f"/api/reports/jobs/{job}").raise_for_status().json()
        if status["status"] not in ("queued", "running"):
            break
        time.sleep(.125)
    assert status["status"] == "done", status
    return job, fetch_files(client, job, status)


def fetch_files(client, job, status=None):
    status = status or client.get(f"/api/reports/jobs/{job}").raise_for_status().json()
    files = {}
    for item in status["outputs"]:
        name = item["name"]
        ext = Path(name).suffix
        if ext in (".docx", ".xlsx"):
            result = client.get(f"/api/reports/jobs/{job}/files/{quote(name,safe='')}")
            assert result.status_code == 200, result.text[:200]
            files[ext] = result.content
    assert set(files) == {".docx", ".xlsx"}
    return files


def verify(files, *, revised=False):
    doc = Document(BytesIO(files[".docx"]))
    paragraphs = [p.text for p in doc.paragraphs]
    assert any("Matrix 16" in s for s in paragraphs)
    assert any("Facet stations" in s for s in paragraphs)
    assert any("Tall devices" in s for s in paragraphs)
    if revised:
        assert len(doc.inline_shapes) >= 3
        assert any("Ordinary pie" in s for s in paragraphs)
        assert any("Ordinary stacked" in s for s in paragraphs)
        for title in ("Ordinary pie", "Ordinary stacked"):
            item = next(p for p in doc.paragraphs if p.text.startswith("图 ") and title in p.text)
            assert item.paragraph_format.keep_with_next
    book = load_workbook(BytesIO(files[".xlsx"]), data_only=True)
    values = dict(list(book["Inspection values"].values)[1:])
    assert len(values) == 24 and values["Rack 01"] == 5 and values["Rack 24"] == 28
    book.close()
    return len(doc.inline_shapes)


def test_original_import_and_disk_repro_blocks_before_analysis_then_real_outputs(tmp_path, monkeypatch, caplog):
    caplog.set_level("INFO", logger="terminator.api")
    app = importlib.import_module("terminator.api.app")
    core = importlib.import_module("terminator.agent_core")
    narrative = importlib.import_module("terminator.narrative.builder")
    monkeypatch.setattr(app, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(app, "_jobs", {})
    monkeypatch.setenv("ENABLE_SCHEDULE", "false")
    source = tmp_path / "source"
    seed(source)
    initial = parts()
    initial["render"]["ledgers"] = {"devices": {"metric": "tall", "sheets":[{
        "sheet_name": "Inspection values", "metric": "tall", "rows": "items",
        "columns": [{"key": "device", "label": "Device"}, {"key": "n", "label": "Value"}],
    }]}}
    calls = Counter()
    def count(obj, name, label):
        original = getattr(obj, name)
        def measured(*args, **kwargs):
            calls[label] += 1
            return original(*args, **kwargs)
        monkeypatch.setattr(obj, name, measured)
    count(app._execd, "submit", "job")
    count(core.TerminatorAgent, "analyze", "analysis")
    count(dataset, "versions", "source")
    count(narrative, "generate_narratives", "narrative")

    with TestClient(app.create_app()) as client:
        good = zipped(initial)
        receipt = inspect_package(client, "chart_layout_908", good)
        assert not [x for x in receipt["findings"] if x["level"] == "error"], receipt
        assert submit_package(client, receipt, good).status_code == 201
        name = receipt["name"]
        target = app.PROFILES_DIR / name
        raw = next(target.glob("render.*"))
        old_render = raw.read_bytes()
        data = read_profile(str(target))["data"]
        dataset.import_local(target, data, source / "charts.csv", replace=False, expected=0)
        snapshot = dataset.current(target, data)
        assert snapshot.rows == 198
        original_snapshot = sha256(snapshot.path.read_bytes()).hexdigest()
        before_job, before = fetch_report(client, name)
        images = verify(before)
        assert images >= 6 and calls["analysis"] == calls["narrative"] == 1
        completed_jobs = set(app._jobs)
        outputs = set((tmp_path / "outputs").iterdir())
        calls.clear()

        for chart in ("pie", "stack_pct"):
            broken = deepcopy(initial)
            cards(broken)[-1]["chart_type"] = chart
            upload = zipped(broken)
            rejected = inspect_package(client, "broken_" + chart, upload)
            findings = [f for f in rejected["findings"] if f["level"] == "error"]
            assert any(f["location"] == BLOCK_PATH and chart in f["message"] and
                       "Tall devices" in f["message"] and "caption.keep_next" in f["message"]
                       for f in findings), rejected
            assert submit_package(client, rejected, upload).status_code == 422
            edit = client.put(f"/api/profiles/{name}", json={"parts": {"render": broken["render"]}})
            assert edit.status_code == 400 and BLOCK_PATH in edit.json()["detail"] and chart in edit.json()["detail"]
            assert raw.read_bytes() == old_render

            raw.write_text(json.dumps(broken["render"], ensure_ascii=False), encoding="utf-8")
            pre = client.get(f"/api/profiles/{name}/metric-check").raise_for_status().json()
            assert pre["status"] == "blocked" and pre["findings"][0]["where"] == [BLOCK_PATH], pre
            assert pre["findings"][0]["kind"] == "invalid_word_pagination"
            denied = client.post("/api/reports/run", json={"profile": name})
            assert denied.status_code == 400 and "caption.keep_next" in denied.json()["detail"], denied.text
            with pytest.raises(ValueError, match="caption.keep_next"):
                core.TerminatorAgent().generate_report(tmp_path / "not_written", profile_path=str(target))
            assert not (tmp_path / "not_written").exists()
            raw.write_bytes(old_render)

        assert not calls, calls
        assert set(app._jobs) == completed_jobs
        assert set((tmp_path / "outputs").iterdir()) == outputs

        repaired = deepcopy(initial)
        bar = {**cards(repaired)[-1], "chart_type": "bar", "title": "Standard bar", "limit": 4}
        pie = {**cards(repaired)[-1], "chart_type": "pie", "title": "Ordinary pie", "limit": 4,
               "word_pagination": {"caption": {"keep_next": True}}}
        stack = {"type": "chart", "chart_type": "stack_pct", "title": "Ordinary stacked", "metric": "trend",
                 "rows": "items", "label": "period", "group": "site", "value": "n",
                 "word_pagination": {"caption": {"keep_next": True}}}
        cards(repaired).extend([bar, pie, stack])
        edit = client.put(f"/api/profiles/{name}", json={"parts": {"render": repaired["render"]}})
        assert edit.status_code == 200, edit.text
        assert client.get(f"/api/profiles/{name}/metric-check").raise_for_status().json()["status"] == "passed"
        after_job, after = fetch_report(client, name)
        assert verify(after, revised=True) == images + 3
        assert f"report job={after_job} stage=docx" in caplog.text
        assert f"report job={after_job} stage=xlsx" in caplog.text
        assert fetch_files(client, before_job) == before
        assert dataset.current(target, data).version == snapshot.version
        assert sha256(snapshot.path.read_bytes()).hexdigest() == original_snapshot
        print("VERIFIED_STATIC_ADMISSION", before_job, after_job, images, images + 3)
