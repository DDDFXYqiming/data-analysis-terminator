from __future__ import annotations

from importlib import import_module
from io import BytesIO
import json
import logging
from pathlib import Path
import time
from urllib.parse import quote

from openpyxl import load_workbook
import pytest

from terminator.analysis.metrics.execution import reusable_result
from terminator.analysis.metrics.result_contract import composition_coverage
from terminator.analysis.metrics.standalone import duration_distribution as dist
from terminator.analysis.metrics.standalone.result_key_join import mark_native_exact
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile
from tests.test_synthetic_inspection_857 import BASE, client_in, import_zip, upload_batch


@pytest.fixture
def case(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "profiles" / "synthetic_inspection"))
    return import_module("duration_reconciliation")


def exact_case(case):
    from types import SimpleNamespace
    spec = dist.Spec.parse({dist.EDGES: ["2", "6"]})
    distribution = dist.Distribution(spec, 24 * dist.UNITS["hours"][0])
    for _, status, hours in case.CASES:
        distribution.add("status_ineligible" if status != "done" else None,
                         "end_missing" if hours is None else "reversed" if hours < 0 else "valid",
                         hours * dist.UNITS["hours"][0] if hours is not None else None)
    output = {**distribution.finish(), case.QUALITY: [{"axis1": "A", "count": 4, "valid_duration": 3},
                     {"axis1": "B", "count": 4, "valid_duration": 2}]}
    definition = SimpleNamespace(module="elapsed_duration_audit",
                                 params={"duration_quality_axes": ["site"], dist.EDGES: ["2", "6"]})
    return definition, output


@pytest.mark.parametrize("bad", ["invalid_removed", "duplicate_bucket", "bad_boundary", "missing_count", "bad_total"])
def test_proof_checks_partition_itself_and_preserves_quality(case, bad):
    definition, output = exact_case(case)
    assert not reusable_result(output) and composition_coverage({**output, "complete": True}, case.BINS) == "unknown"
    assert mark_native_exact(definition, output, 8)["rowset_coverage"] == dict.fromkeys((case.BINS, case.QUALITY), "complete")

    rows = output[case.BINS]
    if bad == "invalid_removed":
        rows.pop()
    elif bad == "duplicate_bucket":
        rows[2]["bucket_order"] = rows[1]["bucket_order"]
    elif bad == "bad_boundary":
        rows[2]["upper_inclusive"] = 2
    elif bad == "missing_count":
        rows[2].pop("count")
    else:
        rows[2]["count"] += 1
    invalid = mark_native_exact(definition, output, 8)
    assert invalid["rowset_coverage"] == {case.QUALITY: "complete", case.BINS: "unknown"}
    assert not reusable_result(invalid)


def run(client, target, name, caplog):
    caplog.clear()
    with caplog.at_level(logging.INFO):
        response = client.post("/api/reports/run", json={"profile": target.name})
        assert response.is_success, response.text
        job = response.json()["jobId"]
        for _ in range(320):
            status = client.get(f"/api/reports/jobs/{job}").raise_for_status().json()
            if status["status"] not in ("queued", "running"):
                break
            time.sleep(.05)
        assert status["status"] == "done" and not status.get("mock"), status.get("error") or status
        xlsx = next(item["name"] for item in status["outputs"] if item["name"].endswith(".xlsx"))
        response = client.get(f"/api/reports/jobs/{job}/files/{quote(xlsx)}").raise_for_status()
    blob = response.content
    (target.parent.parent / f"{name}.xlsx").write_bytes(blob)
    (target.parent.parent / f"{name}.log").write_text(caplog.text, encoding="utf-8")
    print(f"{name} {job} {response.status_code}")
    return load_workbook(BytesIO(blob))


def checks(book):
    return {row[0].value: (*[c.value for c in row[1:4]], row[0].comment.text)
            for row in list(book["数字勾稽"].rows)[1:]}


def _trusted_check(book, case, n):
    found = checks(book)
    for label in (case.QUALITY_CHECK, case.BINS_CHECK):
        value, actual, difference, _ = found[label]
        assert value == n and actual.startswith("=SUM(") and difference.startswith("=C")
    return found


def _saved_ledgers(client, target, ledgers):
    response = client.put(BASE + "/ledgers", json={"ledgers": ledgers, "replace": True})
    assert response.is_success, response.text
    return read_profile(str(target))["render"]["ledgers"]


def test_formal_download_followup_and_verified_reuse(case, tmp_path, monkeypatch, caplog):
    folder = tmp_path / "fixture"
    case.generate(folder)
    with client_in(tmp_path, monkeypatch) as client:
        import_zip(client, folder/"synthetic_inspection.zip")
        target = tmp_path/"profiles/synthetic_inspection"
        upload_batch(client, BASE, folder/"initial.csv")
        first = run(client, target, "initial", caplog)
        found = _trusted_check(first, case, 8)
        assert found[case.QUALITY_CHECK][1] == f"=SUM('{case.QUALITY_TITLE}'!$B$2:$B$3)"
        assert found[case.BINS_CHECK][1] == f"=SUM('{case.BINS_TITLE}'!$B$2:$B$6)"
        assert list(first[case.QUALITY_TITLE].values)[1:] == [("A", 4, 3), ("B", 4, 2)]
        assert [row[1] for row in list(first[case.BINS_TITLE].values)[1:]] == [1, 1, 2, 1, 3]
        assert any(f"Metric scan {case.METRIC} finished pages=1 scanned=8 processed=8 matched=8" in r.message
                   for r in caplog.records)

        ledgers = read_profile(str(target))["render"]["ledgers"]
        duration = ledgers[case.METRIC]["sheets"][1]
        title = "重新命名的分箱"
        duration.update(sheet_name=title, page_rows=2, worksheet_intro={"notes": ["说明不参与求和"]})
        assert _saved_ledgers(client, target, ledgers)[case.METRIC]["sheets"][1]["sheet_name"] == title
        reused = run(client, target, "renamed", caplog)
        formula = _trusted_check(reused, case, 8)[case.BINS_CHECK][1]
        assert formula == f"=SUM('{title}'!$B$3:$B$4,'{title} (续2)'!$B$3:$B$4,'{title} (续3)'!$B$3:$B$3)"
        assert [reused[s]["B3"].value for s in (title, f"{title} (续2)", f"{title} (续3)")] == [1, 2, 3]
        report_work = [json.loads(r.message.removeprefix("Report metric work: ")) for r in caplog.records
                       if r.message.startswith("Report metric work: ")]
        assert any(r["metric"] == case.METRIC and r["work"] == "reuse" for plan in report_work for r in plan)
        assert not any(f"Metric scan {case.METRIC}" in r.message for r in caplog.records)

        title = case.BINS_TITLE
        duration.update(sheet_name=title)
        duration.pop("limit_unbounded")
        duration["limit"] = 2
        _saved_ledgers(client, target, ledgers)
        truncated = checks(run(client, target, "capped", caplog))
        assert truncated[case.BINS_CHECK][:3] == (8, None, None)
        assert "未核对实际合计" in truncated[case.BINS_CHECK][-1]
        assert truncated[case.QUALITY_CHECK][2] == "=C2-B2"

        duration.pop("limit")
        duration["limit_unbounded"] = True
        duration["row_filter"] = {"key": "bucket_order", "op": "lt", "value": 4}
        _saved_ledgers(client, target, ledgers)
        filtered = checks(run(client, target, "filtered", caplog))
        assert filtered[case.BINS_CHECK][:3] == (8, None, None)
        assert filtered[case.QUALITY_CHECK][2] == "=C2-B2"
        assert "未核对实际合计" in filtered[case.BINS_CHECK][-1]

        duration.pop("row_filter")
        _saved_ledgers(client, target, ledgers)
        upload_batch(client, BASE, folder/"append.csv")
        added = run(client, target, "appended", caplog)
        _trusted_check(added, case, 9)
        assert [row[1] for sheet in added.worksheets if sheet.title.startswith(title)
                for row in list(sheet.values)[2:]] == [1, 2, 2, 1, 3]

        metric = next(m for m in read_profile(str(target))["metrics"]["metrics"] if m["id"] == case.METRIC)
        revised = client.post(BASE+"/metrics", json={"id": case.METRIC, "module": metric["module"],
                               "expected_metric": json.dumps(metric), "params": {dist.EDGES: ["2", "6", "7"]}})
        assert revised.status_code == 201, revised.text
        rebinned = run(client, target, "rebinned", caplog)
        _trusted_check(rebinned, case, 9)
        assert [row[1] for sheet in rebinned.worksheets if sheet.title.startswith(title)
                for row in list(sheet.values)[2:]] == [1, 2, 2, 0, 1, 3]

        # Prove true empty in a published, but nonmatching, authorised scope.
        params = read_profile(str(target))["data"]
        params["row_filters"] = [{"field": "site", "op": "eq", "value": "nobody"}]
        write_profile(target, {"data": params})
        empty = run(client, target, "empty", caplog)
        _trusted_check(empty, case, 0)
        assert [row[1] for sheet in empty.worksheets if sheet.title.startswith(title)
                for row in list(sheet.values)[2:]] == [0] * 6


@pytest.mark.parametrize("risk", ["unknown", "partial", "denied", "sample", "missing_count", "missing_control"])
def test_uncertified_check_does_not_fake_equality(case, tmp_path, risk):
    from terminator.render.xlsx_ledger import render_ledger

    definition, output = exact_case(case)
    proven = mark_native_exact(definition, output, 8)
    control = {"total": 8}
    if risk in ("unknown", "partial", "denied"):
        proven["rowset_coverage"][case.BINS] = risk
    elif risk == "sample":
        proven = {**proven, "sample": True}
    elif risk == "missing_count":
        proven[case.BINS][2].pop("count")
    else:
        control = {"status": "denied"}
    profile = case.focused()
    path = tmp_path/"negative.xlsx"
    report = {"metric_results": {case.METRIC: proven, case.CONTROL: control}}
    render_ledger(report, profile["render"], path, full_profile=profile)
    found = checks(load_workbook(path))
    assert found[case.BINS_CHECK][2] is None
    assert found[case.BINS_CHECK][1] is None or risk == "missing_control"
    if risk == "missing_control":
        assert "未取得独立控制值" in found[case.BINS_CHECK][-1]
    elif risk == "missing_count":
        assert "未当作零" in found[case.BINS_CHECK][-1]
    else:
        assert "未核对实际合计" in found[case.BINS_CHECK][-1]
    assert (found[case.QUALITY_CHECK][2] is None) == (risk in ("sample", "missing_control"))
