import importlib
import io
import time
import zipfile

import pytest
import yaml
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.config.profile import read_profile


def sample_files():
    """One fictional local plan with editable fields, dependent metric, blocks, layout and ledger."""
    def field(key, label):
        return {"key": key, "label": label}

    sections = {
        "main": {"blocks": [
            {"type": "text", "text": "合成样本口径"},
            {"type": "table", "metric": "sales", "title": "区域金额表", "rows": "items",
             "columns": [field("region", "区域"), field("amount", "合计金额")]},
        ]},
    }
    configs = {
        "data": {
            "engine": "duckdb", "adapter": "field_pool", "target_month": "2026-06",
            "month_field": "month", "field_aliases": {"区域": "region", "金额": "amount", "月份": "month"},
            "required_fields": ["region", "amount", "month"],
            "field_types": {"region": "string", "amount": "number", "month": "string"},
            "dataset_id": "ds_" + "0" * 32, "es_password": "fictional omitted value",
        },
        "metrics": {"metrics": [
            {"id": "sales", "module": "aggregate", "dimensions": [{"key": "region", "field": "region"}],
             "measures": [{"key": "amount", "field": "amount", "op": "sum"}]},
            {"id": "totals", "module": "aggregate", "measures": [{"key": "val", "field": "amount", "op": "sum"}]},
            {"id": "roundtrip", "module": "metric_formula", "inputs": {"x": "totals"},
             "formula_bindings": ["x=values.val"], "formula_expression": "x * 1"},
        ]},
        "report": {
            "title": "异地销售月报", "chapters": [{"id": "main_ch", "number": 1, "title": "虚构地区",
                "sections": [{"id": "main", "title": "金额核对", "renderer": "table_section",
                              "metrics": ["sales", "roundtrip"]}]}],
            "outputs": {"markdown": [{"filename": "sale.md", "key": "overview_md"}], "html": [{"filename": "sale.html", "key": "overview_html"}],
                        "docx": [{"filename": "sale.docx", "key": "overview_docx"}]},
        },
        "render": {"content_templates": {"sections": sections}, "ledger_filename": "sales.xlsx",
                   "docx": {"fonts": {"body": {"size": 16}}},
                   "ledgers": {"sales": {"metric": "sales", "sheets": [
                       {"sheet_name": "分组", "columns": [field("region", "区域"), field("amount", "金额")]}
                   ]}}},
        "narrative": {"common_rules_path": "prompts/reference.md", "llm": {"api_key": "fictional omitted value"}},
    }
    return {f"{part}.yaml": yaml.safe_dump(config, allow_unicode=True, sort_keys=False).encode()
            for part, config in configs.items()} | {
        "prompts/reference.md": "约定：用虚构地区".encode(),
        "data.yaml.bak": b"stale",
        ".env": b"UNRELATED=ignored",
        "business.csv": b"not business data for this import",
    }


def upload_zip(files, prefix="old/"):
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, payload in files.items():
            zf.writestr(prefix + name, payload)
    return {"files": ("old.zip", target.getvalue())}


@pytest.fixture
def instance(tmp_path, monkeypatch):
    api = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(api, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(api, "_jobs", {})
    with TestClient(api.create_app()) as client:
        yield client, tmp_path / "profiles"


def check(client, upload, name="ported"):
    return client.post("/api/profile-import/check", files=upload, data={"name": name})


def commit(client, upload, review, confirmed=True):
    return client.post("/api/profile-import/commit", files=upload, data={
        "name": review["requestedName"], "checked_name": review["name"], "digest": review["digest"],
        "reviewed_source": str(confirmed).lower(),
    })


def no_errors(response):
    assert response.is_success, response.text
    review = response.json()
    assert not [x for x in review["findings"] if x["level"] == "error"], review
    return review


def test_profile_zip_roundtrip_and_formal_outputs(instance, monkeypatch):
    client, root = instance
    files = sample_files()
    upload = upload_zip(files)
    agent = importlib.import_module("terminator.agent_core")

    def forbidden(*_, **__):
        pytest.fail("offline import and local computation must not contact Elasticsearch")

    monkeypatch.setattr(agent, "create_es_client", forbidden)
    review = no_errors(check(client, upload))
    assert review["counts"] == {"metrics": 3, "chapters": 1, "sections": 1, "ledgers": 1}
    assert review["period"] == "2026-06"
    assert review["skipped"] == ["old/.env", "old/business.csv", "old/data.yaml.bak"]
    assert not root.exists()
    assert commit(client, upload, review, confirmed=False).status_code == 422
    assert not root.exists()
    assert commit(client, upload, review).status_code == 201
    assert client.get("/api/profiles").json() == {"profiles": [{"name": "ported", "description": "异地销售月报"}]}
    target = root / "ported"
    result = read_profile(str(target))
    assert not (target / ".env").exists() and not (target / "business.csv").exists()
    assert not (target / "data.yaml.bak").exists()
    assert result["data"]["dataset_id"] != "ds_" + "0" * 32
    assert "es_password" not in result["data"] and "api_key" not in result["narrative"]["llm"]
    assert (target / "prompts/reference.md").read_bytes() == files["prompts/reference.md"]
    for key in ["report", "metrics", "render"]:
        assert result[key] == yaml.safe_load(files[key + ".yaml"])
    base = "/api/profiles/ported"
    assert client.get(base).json()["dataset"]["version"] == 0
    editor = client.get(base + "/editor-context").json()
    assert [m["id"] for m in editor["parts"]["metrics"]["metrics"]] == ["sales", "totals", "roundtrip"]
    checked = client.get(base + "/source-check?includeStats=true").json()
    assert checked["engine"] == "duckdb" and checked["dataset"]["rowCount"] == 0
    sent = client.post(base + "/import", files={
        "file": ("sample.csv", "区域,金额,月份\nA,17.25,2026-06\nB,29.75,2026-06\n".encode()),
    })
    assert sent.is_success, sent.text
    trial = client.get("/api/reports/preview", params={"profile": "ported"})
    assert trial.is_success and not trial.json()["mock"], trial.text
    table = trial.json()["chapters"][0]["sections"][0]["blocks"][1]
    assert table["data"]["items"] == [{"region": "A", "amount": 17.25}, {"region": "B", "amount": 29.75}]
    response = client.post("/api/reports/run", json={"profile": "ported"})
    assert response.is_success, response.text
    job = response.json()["jobId"]
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        status = client.get(f"/api/reports/jobs/{job}").json()
        if status["status"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert status["status"] == "done", status

    def get(name):
        response = client.get(f"/api/reports/jobs/{job}/files/{name}")
        assert response.is_success, response.text
        return response.content

    assert b"17.25" in get("sale.md") and b"29.75" in get("sale.html")
    decoded = Document(io.BytesIO(get("sale.docx")))
    assert "17.25" in [c.text for table in decoded.tables for row in table.rows for c in row.cells]
    workbook = load_workbook(io.BytesIO(get("sales.xlsx")), read_only=True, data_only=True)
    assert workbook.sheetnames == ["分组"]
    assert list(workbook.active.values) == [("区域", "金额"), ("A", 17.25), ("B", 29.75)]


def test_no_overwrite_and_recheck_if_files_or_name_change(instance):
    client, root = instance
    files = sample_files()
    data = upload_zip(files)
    before = no_errors(check(client, data))
    changed = upload_zip(files | {"business.csv": b"changed bytes"})
    assert commit(client, changed, before).status_code == 409
    assert commit(client, data, before).status_code == 201
    assert commit(client, data, before).status_code == 409
    again = no_errors(check(client, data))
    assert again["name"] == "ported_2" and again["renamed"]
    original = (root / "ported" / "report.json").read_bytes()
    assert commit(client, data, again).status_code == 201
    assert original == (root / "ported" / "report.json").read_bytes()


@pytest.mark.parametrize("mode", ["missing", "bad_zip", "invalid_path", "duplicate", "bad_yaml", "no_module", "bad_output"])
def test_bad_packages_do_not_leave_profiles(instance, mode):
    client, root = instance
    files = sample_files()
    if mode == "missing":
        del files["render.yaml"]
    if mode == "duplicate":
        files["metrics.yml"] = files["metrics.yaml"]
    if mode == "bad_yaml":
        files["metrics.yaml"] = b"metrics: []\nmetrics: []"
    if mode == "no_module":
        files["metrics.yaml"] = files["metrics.yaml"].replace(b"module: aggregate", b"module: absent_module")
    if mode == "bad_output":
        files["report.yaml"] = files["report.yaml"].replace(b"sale.md", b"other/folder.md")
    if mode == "invalid_path":
        files["other:name.txt"] = b"excluded name"
    data = upload_zip(files) if mode != "bad_zip" else {"files": ("old.zip", b"not a zip archive")}
    response = check(client, data)
    if mode in {"no_module", "bad_output"}:
        assert response.is_success, response.text
        assert any(x["level"] == "error" for x in response.json()["findings"])
        assert commit(client, data, response.json()).status_code == 422
    else:
        assert response.status_code == 422, response.text
    assert not root.exists()


def test_elasticsearch_directory_preview_never_opens_source(instance, monkeypatch):
    client, root = instance
    files = sample_files()
    files["data.yaml"] = b"target_month: 202606\nes_index: approved_orders\nes_url: not carried\n"
    import terminator.data.es_client as es_client

    def no_connection(*_, **__):
        pytest.fail("Import must not open Elasticsearch")

    monkeypatch.setattr(es_client, "create_es_client", no_connection)
    args = {
        "files": [("files", (path.rsplit("/", 1)[-1], data)) for path, data in files.items()],
        "data": {"name": "remote_plan", "paths": [f"old/{name}" for name in files]},
    }
    review = no_errors(client.post("/api/profile-import/check", **args))
    assert review["index"] == "approved_orders" and review["period"] == "202606"
    args["data"].update(checked_name=review["name"], digest=review["digest"], reviewed_source="true")
    assert client.post("/api/profile-import/commit", **args).status_code == 201
    assert read_profile(str(root / "remote_plan"))["data"] == {"target_month": 202606, "es_index": "approved_orders"}
    assert not (root.parent / "data").exists()


def test_failed_publish_rolls_back_and_keeps_original(instance, monkeypatch):
    client, root = instance
    root.mkdir()
    original = root / "existing"
    original.mkdir()
    (original / "keep").write_text("do not replace")
    data = upload_zip(sample_files())
    review = no_errors(check(client, data))
    original_replace = type(root).replace

    def fail_report(self, target):
        if self.name == "report.json" and self.parent.name.startswith(".profile-import-"):
            raise OSError("simulated interruption")
        return original_replace(self, target)

    monkeypatch.setattr(type(root), "replace", fail_report)
    assert commit(client, data, review).status_code == 500
    assert [p.name for p in root.iterdir()] == ["existing"]
    assert (original / "keep").read_text() == "do not replace"


def test_old_output_keys_are_individually_normalized(instance):
    client, root = instance
    files = sample_files()
    report = yaml.safe_load(files["report.yaml"])
    for outputs in report["outputs"].values():
        del outputs[0]["key"]
    files["report.yaml"] = yaml.safe_dump(report, allow_unicode=True).encode()
    data = upload_zip(files)
    reviewed = no_errors(check(client, data))
    assert sum("分配唯一标识" in item["message"] for item in reviewed["findings"]) == 3
    assert commit(client, data, reviewed).status_code == 201
    assert len({outputs[0]["key"] for outputs in read_profile(str(root / "ported"))["report"]["outputs"].values()}) == 3


def test_older_unbound_es_profile_can_name_local_index_without_yaml_changes(instance):
    client, root = instance
    files = sample_files() | {"data.yaml": b"target_month: 202606"}
    upload = upload_zip(files)
    first = check(client, upload).json()
    assert any(x["level"] == "error" and x["location"] == "data.es_index" for x in first["findings"])
    args = {"name": "ported", "source_index": "orders_local"}
    reviewed = no_errors(client.post("/api/profile-import/check", data=args, files=upload))
    assert reviewed["index"] == "orders_local"
    args.update(checked_name=reviewed["name"], digest=reviewed["digest"], reviewed_source="true")
    changed_name = {**args, "source_index": "another_local_index"}
    assert client.post("/api/profile-import/commit", files=upload, data=changed_name).status_code == 409
    assert client.post("/api/profile-import/commit", files=upload, data=args).status_code == 201
    assert read_profile(str(root / "ported"))["data"]["es_index"] == "orders_local"
