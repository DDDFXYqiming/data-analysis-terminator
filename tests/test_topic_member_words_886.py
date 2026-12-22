"""The same authorized data, but two independently computed denominators."""

import csv
from io import BytesIO, StringIO
import importlib
import json
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import quote
from zipfile import ZipFile

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from terminator.analysis.metrics.result_contract import composition_fields, describe
from terminator.analysis.metrics.standalone import topic_text_review as review
from terminator.analysis.metrics.standalone.topic_facts import Module
from terminator.config.profile import read_profile
from terminator.config.schema import MetricDefinition
from terminator.data.source import requires_real

FIXTURE = Path(__file__).resolve().parents[1] / "profiles" / "device_member_words_886"
CONFIG = read_profile(str(FIXTURE))
METRIC = CONFIG["metrics"]["metrics"][0]


def collect(records, **opts):
    definition = MetricDefinition(id="audit", module="topic_facts",
                                  params={**{k: v for k, v in METRIC.items() if k not in {"id", "module"}}, **opts})
    return Module().normalize_pages(
        definition, ([{"_source": row}] for row in records), {"data_profile": CONFIG["data"]})


def by_word(result):
    return {(r["record_scope"], r["region"], r["theme"], r["word_slot"]): r
            for r in result[review.MEMBER_WORDS]}


def measure(row):
    return tuple(row[k] for k in ("sample_size", "valid_text_rows", *review.TERM_MEASURES))


def baseline(result):
    words = by_word(result)
    assert measure(words["all", "A", "热", 1]) == (4, 4, 3, 6, 75)
    assert measure(words["all", "A", "热", 2]) == (4, 4, 1, 1, 25)
    assert measure(words["exact_members", "A", "热", 1]) == (2, 2, 2, 4, 100)
    assert measure(words["exact_members", "A", "热", 2]) == (2, 2, 0, 0, 0)
    assert measure(words["exact_members", "B", "热", 1]) == (0, 0, 0, 0, None)
    assert words["exact_members", "B", "热", 1]["status"] == "empty_scope"
    assert words["all", "A", "热", 1]["label_rank"] == 1
    assert words["exact_members", "A", "热", 1]["label_rank"] == words["exact_members", "A", "电", 1]["label_rank"] == 1


def fixture_rows(file="sample.csv"):
    return list(csv.DictReader((FIXTURE/file).read_text(encoding="utf-8").splitlines()))


def test_literal_words_reuse_exact_members_and_never_publish_private_source_keys():
    data = fixture_rows()
    result = collect(data)
    baseline(result)
    words = by_word(result)
    assert measure(words["exact_members", "A", "电", 1]) == (2, 2, 0, 0, 0)
    text = json.dumps(result, ensure_ascii=False)
    assert not any(s in text for s in ("温度高", "温度低", "供电中断", "private-s1", "demo-001"))
    after = collect(data + fixture_rows("append.csv"))
    assert after[review.MEMBER_SCOPES][0]["member_rows"] == 5
    assert measure(by_word(after)["exact_members", "A", "提示", 1]) == (1, 1, 1, 2, 100)
    assert measure(by_word(after)["exact_members", "A", "热", 1]) == (2, 2, 2, 4, 100)
    split = collect(data + fixture_rows("append.csv"), topic_review_member_window="per_month",
                    topic_review_member_month_field="period")
    assert measure(by_word(split)["exact_members", "A", "热", 1]) == (1, 1, 1, 2, 100)

    shape = describe("topic_facts", METRIC, result)
    assert composition_fields(shape, review.MEMBER_WORDS)["word_slot"]["group"] is True
    assert composition_fields(shape, review.MEMBER_WIDE)["word_1_hit_pct"]["type"] == "number"
    assert shape["compositionCoverage"][review.MEMBER_WORDS] == "complete"


def test_no_member_evidence_is_unknown_not_a_zero():
    data = fixture_rows()
    result = collect([{**data[0], "device": ""}, *data[1:]])
    words = by_word(result)
    assert measure(words["all", "A", "热", 1]) == (4, 4, 3, 6, 75)
    unknown = words["exact_members", "A", "热", 1]
    assert unknown["status"] == "unavailable" and measure(unknown) == (None,) * 5
    assert result[review.MEMBER_SCOPES][0]["member_rows"] is None
    assert result["rowset_coverage"][review.MEMBER_WORDS] == "limited"
    assert requires_real({"data": {"engine": "elasticsearch"}, "metrics": {"metrics": [METRIC]}})
    assert not requires_real({"data": {"engine": "elasticsearch"},
                              "metrics": {"metrics": [{**METRIC, review.MEMBERS: False}]}})
    with pytest.raises(ValueError, match="不能作为词表输出"):
        collect(data, topic_review_axes=["region", "theme", "category"], category_field="device")


def csv_payload(rows):
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CONFIG["data"]["required_fields"])
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode()


def import_profile(client):
    package = BytesIO()
    with ZipFile(package, "w") as z:
        for part in ("data", "metrics", "report", "render"):
            file = FIXTURE / f"{part}.yaml"
            z.writestr(file.name, file.read_bytes())
    data = {"name": "device_members_qc"}
    files = {"files": ("member-words.zip", package.getvalue())}
    checked = client.post("/api/profile-import/check", data=data, files=files)
    assert checked.is_success, checked.text
    result = checked.json()
    assert not [x for x in result["findings"] if x["level"] == "error"], result
    response = client.post("/api/profile-import/commit", files=files, data={
        **data, "checked_name": result["name"], "digest": result["digest"], "reviewed_source": "true",
    })
    assert response.status_code == 201, response.text
    return result["name"]


def test_import_save_cross_page_word_xlsx_and_recalculate_members(tmp_path, monkeypatch):
    api = importlib.import_module("terminator.api.app")
    from terminator.analysis.portable import runtime
    from terminator.data.revisions import storage

    monkeypatch.setattr(api, "PROFILES_DIR", tmp_path/"profiles")
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(api, "_jobs", {})
    init = fixture_rows()
    fillers = [{"record_id": f"stress-{i}", "site": "Extra", "device": f"opaque-{i}", "period": "2026-02",
                "day": "2026-02-02", "fault_tag": "其他", "remarks": f"合成{i}" + ("长"*350 if i % 2 else "")}
               for i in range(10_012)]
    docs = [init[0], *fillers, *init[1:]]
    page_sizes = []
    orig = runtime.record_pages

    def record_pages(*args, **kwargs):
        for page in orig(*args, **kwargs):
            page_sizes.append(len(page["hits"]["hits"]))
            yield page

    monkeypatch.setattr(runtime, "record_pages", record_pages)
    with TestClient(api.create_app()) as client:
        name = import_profile(client)
        path = tmp_path/"profiles"/name
        base = f"/api/profiles/{name}"
        cfg = read_profile(str(path))
        assert cfg["data"]["dataset_id"] != CONFIG["data"]["dataset_id"]
        missing = client.post("/api/reports/run", json={"profile": name})
        assert missing.status_code == 400 and "先导入" in missing.text, missing.text
        assert not client.get("/api/reports/jobs", params={"profile": name}).json()["jobs"]

        def upload(records, filename):
            data = csv_payload(records)
            r = client.post(base+"/import", files={"file": (filename, data)})
            assert r.is_success, r.text
            return r.json()

        def preview(metric):
            reply = client.post("/api/metrics/preview", json={"profile": name, "metric": metric})
            assert reply.is_success and reply.json()["mock"] is False, reply.text
            return reply.json()["data"]

        def save(metric, **params):
            reply = client.post(base+"/metrics", json={"id": metric["id"], "module": metric["module"],
                                "expected_metric": json.dumps(metric), "params": params})
            assert reply.status_code == 201, reply.text
            return read_profile(str(path))["metrics"]["metrics"][0]

        def run(success):
            task = client.post("/api/reports/run", json={"profile": name}).raise_for_status().json()["jobId"]
            deadline = monotonic()+25
            while monotonic() < deadline:
                report = client.get("/api/reports/jobs/" + task).raise_for_status().json()
                if report["status"] not in {"queued", "running"}:
                    break
                sleep(.04)
            if not success:
                assert report["status"] == "error" and not report["outputs"], report
                assert "扫描行数上限" in str(report), report
                return task, {}
            assert report["status"] == "done", report
            files = {}
            for out in report["outputs"]:
                file = out["name"]
                files[Path(file).suffix] = client.get(f"/api/reports/jobs/{task}/files/{quote(file)}").raise_for_status().content
            return task, files

        assert upload(docs, "two-periods.csv")["dataset"]["rowCount"] == 10_019
        metric = cfg["metrics"]["metrics"][0]
        saved = save(metric, topic_review_short_max=4)
        assert saved[review.MEMBERS] is True
        assert client.get(base+"/metric-check").raise_for_status().json()["status"] == "passed"
        page_sizes.clear()
        job, files = run(True)
        assert {".docx", ".xlsx"}.issubset(files)
        assert [10_000, 19] == page_sizes
        assert not list((storage(path)/"member-scratch").iterdir())
        workbook = load_workbook(BytesIO(files[".xlsx"]), read_only=True, data_only=True)
        try:
            idx = {r[:4]: r[4:] for r in list(workbook["范围词位"].values)[1:]}
            assert idx["all", "A", "热", 1][:5] == (4, 4, 3, 6, 75)
            assert idx["exact_members", "A", "热", 1][:5] == (2, 2, 2, 4, 100)
            assert idx["exact_members", "B", "热", 1][:5] == (0, 0, 0, 0, None)
            wide = {r[:3]: r[3:] for r in list(workbook["词位宽表"].values)[1:]}
            assert wide["all", "A", "热"] == (4, 3, 1)
            assert wide["exact_members", "A", "热"] == (2, 2, 0)
            assert any(row == ("all", "A", "热", 1, 75) for row in workbook["可组合比例"].values)
            all_excel = str([list(w.values) for w in workbook.worksheets])
        finally:
            workbook.close()
        doc = Document(BytesIO(files[".docx"]))
        doc_rows = [tuple(c.text.strip() for c in row.cells) for table in doc.tables for row in table.rows]
        [ordinary] = [r for r in doc_rows if r[:4] == ("all", "A", "热", "1")]
        [members] = [r for r in doc_rows if r[:4] == ("exact_members", "A", "热", "1")]
        assert tuple(map(float, ordinary[4:9])) == (4, 4, 3, 6, 75)
        assert tuple(map(float, members[4:9])) == (2, 2, 2, 4, 100)
        for content in (all_excel, str(doc_rows)):
            assert not any(private in content for private in ("private-s1", "温度高", "温度低", "demo-001", "opaque-"))

        assert upload(fixture_rows("append.csv"), "later.csv")["dataset"]["rowCount"] == 10_020
        expanded = preview(saved)
        assert expanded[review.MEMBER_SCOPES][0]["member_rows"] == 5
        assert measure(by_word(expanded)["exact_members", "A", "提示", 1]) == (1, 1, 1, 2, 100)
        month = save(saved, topic_review_member_window="per_month", topic_review_member_month_field="period")
        assert measure(by_word(preview(month))["exact_members", "A", "热", 1]) == (1, 1, 1, 2, 100)
        data = read_profile(str(path))["data"]
        narrowed = client.put(base, json={"data": {**data, "target_month": "2026-01"}})
        assert narrowed.is_success, narrowed.text
        jan = preview(month)
        assert jan[review.MEMBER_SCOPES][0]["input_rows"] == 1
        assert measure(by_word(jan)["exact_members", "A", "热", 1]) == (0, 0, 0, 0, None)

        assert client.put(base, json={"data": data}).is_success
        changed = save(month, topic_review_short_max=6)
        assert changed[review.MEMBERS] is True
        monkeypatch.setattr(review, "MAX_MEMBER_ROWS", 2)
        failed, _ = run(False)
        assert not list((storage(path)/"member-scratch").iterdir())
    print(f"Formal {job}: real DuckDB 10,019 rows in [10000,19], Word/XLSX verified; no-artifact failure {failed}")
