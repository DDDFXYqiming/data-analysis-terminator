import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.api.report_reading import review_router
from terminator.report_history import describe_report_dir, write_manifest


SOURCE = "# 星屿五月经营报告\n\n投诉 273 单 / 10,000 单，投诉率 2.73%。\n"


def archive(root, name="report_archive_01", period="202605", *, mock=False):
    directory = root / name
    file = directory / "markdown" / "2026-12-误导性的文件名.md"
    file.parent.mkdir(parents=True)
    file.write_text(SOURCE, encoding="utf-8")
    write_manifest(directory, profile="cafe", generated_at=1800000000,
                   outputs={"report": file}, extra={"report_month": period, "mock": mock})
    return file


def client_for(tmp_path):
    outputs = tmp_path / "outputs"
    app = FastAPI()
    app.include_router(review_router(tmp_path / "drafts", outputs_root=outputs))
    return TestClient(app), outputs


def route(file):
    return "/api/report-reviews/from-archive/" + file.parents[1].name


def test_exact_archived_version_and_concurrent_resume(tmp_path):
    client, outputs = client_for(tmp_path)
    one = archive(outputs)
    two = archive(outputs, "report_archive_02")
    assert describe_report_dir(one.parents[1])["report_month"] == "2026-05"
    assert describe_report_dir(one.parents[1])["next_month"] == "2026-06"
    before = {path: path.read_bytes() for path in (one, one.parents[1] / "manifest.json")}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client.post(route(one)), range(2)))
    assert [r.status_code for r in results] == [200, 200]
    draft, same = (r.json() for r in results)
    key = draft["id"]
    assert same == draft
    assert "273" in draft["blocks"][1]["text"]
    assert draft["archive"]["profile"] == "cafe"
    assert draft["archive"]["month"] == "2026-05"
    assert draft["archive"]["next_month"] == "2026-06"
    assert draft["periods"]["2026-05"]["id"] == key
    assert draft["digest"] == hashlib.sha256(before[one]).hexdigest()
    endpoint = "/api/report-reviews/" + key
    assert client.put(endpoint + "/decisions/1", json={"status": "confirmed", "revision": 0, "note": "人工已核", "month": "2026-05"}).is_success
    assert client.put(endpoint + "/periods", json={"key": key, "month": "2026-06"}).status_code == 422
    assert client.post(route(one)).json()["decisions"]["1"]["note"] == "人工已核"
    assert client.post(route(two)).json()["id"] != key
    assert len(client.get("/api/report-reviews").json()) == 2
    assert {path: path.read_bytes() for path in before} == before
    one.write_text("# 不应覆盖旧草稿", encoding="utf-8")
    assert client.post(route(one)).status_code == 409
    assert "273" in client.get(endpoint).json()["blocks"][1]["text"]


@pytest.mark.parametrize(("month", "mock"), [("", False), ("2026-13", False), ("2026-12", True)])
def test_archives_without_verified_month_or_real_run_stay_read_only(tmp_path, month, mock):
    client, outputs = client_for(tmp_path)
    file = archive(outputs, period=month, mock=mock)
    assert describe_report_dir(file.parents[1])["continuation_file"] is None
    assert file.is_file()
    assert client.post(route(file)).status_code == 422
    assert client.get("/api/report-reviews").json() == []


def test_manifest_needs_one_declared_regular_source(tmp_path):
    client, outputs = client_for(tmp_path)
    file = archive(outputs, period="2026-12")
    assert describe_report_dir(file.parents[1])["next_month"] == "2027-01"
    other = file.with_name("other.md")
    other.write_text(SOURCE, encoding="utf-8")
    manifest = file.parents[1] / "manifest.json"
    meta = json.loads(manifest.read_text())
    meta["files"]["second"] = "markdown/other.md"
    manifest.write_text(json.dumps(meta), encoding="utf-8")
    assert client.post(route(file)).status_code == 422
    del meta["files"]["second"]
    file.unlink()
    file.symlink_to(other)
    manifest.write_text(json.dumps(meta), encoding="utf-8")
    assert client.post(route(file)).status_code == 422


def test_only_next_period_can_be_confirmed_without_its_own_finished_report(tmp_path):
    client, outputs = client_for(tmp_path)
    file = archive(outputs)
    draft = client.post(route(file)).json()
    endpoint = "/api/report-reviews/" + draft["id"]
    data = "订单号,取消状态,投诉标记,订单日期\n1,有效,是,2026-06-15\n2,有效,否,2026-06-15\n3,取消,是,2026-06-15"
    r = client.post(endpoint + "/materials", data={"month": "2026-06"}, files={"material": ("june.csv", data)})
    assert r.is_success, r.text
    fields = {"order": "订单号", "status": "取消状态", "complaint": "投诉标记", "cancelled": "取消", "flagged": "是"}
    trial = client.post(endpoint + "/trial", json={**fields, "revision": r.json()["revision"]}).json()
    old, current = trial["periods"]
    assert old["month"] == "2026-05" and old["source_rate"] == "2.73" and old.get("orders") is None
    assert current["month"] == "2026-06" and current["source"] == ""
    assert current["orders"]["denominator"] == 2 and current["orders"]["numerator"] == 1
    assert current["orders"]["mom"] == ""
    decision = client.put(endpoint + "/trial", json={"model": "orders", "revision": trial["revision"]})
    assert decision.is_success, decision.text
    result = client.get(endpoint + "/handoff").json()
    assert result["ready"] and result["periods"] == ["2026-06"]


def test_archive_original_download_is_the_exact_version_and_never_falls_back(tmp_path):
    client, outputs = client_for(tmp_path)
    file = archive(outputs)
    other = archive(outputs, "report_newer")
    draft = client.post(route(file)).json()
    endpoint = "/api/report-reviews/" + draft["id"] + "/archive-original"
    assert client.get(endpoint).json() == {"status": "available"}
    original = client.get(endpoint + "?download=true")
    assert original.content == SOURCE.encode()
    assert original.headers["content-disposition"].startswith("attachment;")
    file.write_text("# 同名但不同版本", encoding="utf-8")
    assert client.get(endpoint).json() == {"status": "changed"}
    assert client.get(endpoint + "?download=true").status_code == 409
    file.unlink()
    assert other.is_file()
    assert client.get(endpoint).json() == {"status": "missing"}
    assert client.get(endpoint + "?download=true").status_code == 404
