import importlib
import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from terminator.api import operations
from terminator.report_history import write_manifest


@pytest.fixture
def service(tmp_path, monkeypatch):
    api = importlib.import_module("terminator.api.app")
    target = tmp_path / "profiles" / "synthetic"
    target.mkdir(parents=True)
    (target.parent / "other").mkdir()
    for part, value in [
        ("data", {"adapter": "excel", "es_index": "fictional", "field_types": {
            "group": "keyword", "units": "integer", "memo": "text"
        }, "field_aliases": {"原分组": "group", "份数": "units", "旧备注": "memo"},
            "required_fields": ["group"], "field_roles": {"units": "calculate"}}),
        ("report", {"title": "{report_period} 虚构方案", "chapters": []}),
        ("metrics", {"metrics": [{"id": "one", "field": "group.keyword"}, {"id": "two", "field": "units"}]}),
    ]:
        (target / (part + ".json")).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(api, "PROFILES_DIR", target.parent)
    client = TestClient(api.create_app())
    yield client, target, tmp_path / "outputs", api._operation_version
    client.close()


def review(service, **operation):
    client, target, _, revision = service
    spec = {"profile": target.name, "requestId": uuid4().hex, "revision": revision(target), **operation}
    result = client.post("/api/operations/review", json=spec)
    return spec, result


def confirm(client, spec, ticket):
    return client.post(f"/api/operations/{ticket['id']}/confirm",
                       data={"proof": ticket["proof"], "request": json.dumps(spec)})


def capture(target):
    return {item.name: item.read_bytes() for item in target.glob("*.json")}


@pytest.mark.parametrize("state", ["reject", "expire", "drift"])
def test_terminal_or_stale_confirmation_never_changes_formal_files(service, monkeypatch, state):
    client, target, _, _ = service
    spec, result = review(service, kind="rename-profile", title="正式新显示名")
    assert result.status_code == 200, result.text
    ticket = result.json()
    if state == "reject":
        rejected = client.post(f"/api/operations/{ticket['id']}/reject", json={"proof": ticket["proof"]})
        assert rejected.json()["status"] == "rejected"
    elif state == "expire":
        monkeypatch.setattr(operations.time, "time", lambda: ticket["expiresAt"] + 1)
    else:
        path = target / "metrics.json"
        path.write_bytes(path.read_bytes() + b"\n")
    before = capture(target)
    result = confirm(client, spec, ticket)
    assert capture(target) == before
    if state == "drift":
        assert result.status_code == 409, result.text
    else:
        assert result.json()["status"] == {"reject": "rejected", "expire": "expired"}[state]


def test_confirm_title_preserves_other_parts_and_report_period(service):
    client, target, _, _ = service
    before = capture(target)
    spec, result = review(service, kind="rename-profile", title="正式新显示名")
    assert result.status_code == 200, result.text
    ticket = result.json()
    assert any("虚构方案 → 正式新显示名" in line for line in ticket["impact"])
    assert capture(target) == before
    accepted = confirm(client, spec, ticket)
    assert accepted.json()["status"] == "done"
    assert accepted.json()["result"] == {"title": "正式新显示名"}
    after = capture(target)
    assert json.loads(after.pop("report.json"))["title"] == "{report_period} 正式新显示名"
    before.pop("report.json")
    assert before == after
    assert confirm(client, spec, ticket).json()["status"] == "done"


def archive(outputs: Path, key: str, profile: str, *, count: int = 1):
    folder = outputs / key
    (folder / "html").mkdir(parents=True)
    (folder / "ledger").mkdir()
    files = {}
    for i in range(count):
        item = folder / "html" / f"报告{i}.html"
        item.write_text(f"<h1>仅用于本地验收：{key}/{i}</h1>", encoding="utf-8")
        files[f"html{i}"] = item
    sheet = folder / "ledger" / "台账.xlsx"
    workbook = Workbook()
    workbook.active.title = "虚构表"
    workbook.active.append(["笔数", 37])
    workbook.save(sheet)
    files["ledger"] = sheet
    write_manifest(folder, profile=profile, title=key, generated_at=1796097600, outputs=files)
    return folder, files


def test_archive_requires_exact_profile_generation_and_declared_filename(service):
    client, _, outputs, _ = service
    _, files = archive(outputs, "exact", "synthetic", count=2)
    archive(outputs, "unrelated", "other")
    route = "/api/profiles/synthetic/archive-selection"
    p = {"archive": "exact", "kind": "html", "filename": "报告0.html"}
    assert client.get(route, params={"archive": "unrelated", "kind": "html"}).status_code == 404
    assert client.get(route, params={"archive": "exact", "kind": "html"}).status_code == 409
    assert client.get(route, params={**p, "filename": "未登记的文件.html"}).status_code == 404
    result = client.get(route, params=p)
    assert result.status_code == 200, result.text
    identity = result.json()
    assert identity["profile"] == "synthetic" and identity["filename"] == "报告0.html"
    versioned = {**p, "version": identity["version"]}
    downloaded = client.get(route + "/file", params=versioned)
    assert downloaded.content == files["html0"].read_bytes()
    assert downloaded.headers["content-disposition"].startswith("attachment")
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    files["html0"].write_text("<p>不同生成物</p>", encoding="utf-8")
    assert client.get(route + "/file", params=versioned).status_code == 409

    selection = client.get(route, params={"archive": "exact", "kind": "xlsx"}).json()
    grid = client.get(route + "/sheets", params={k: selection[k] for k in ("archive", "filename", "version")})
    assert grid.status_code == 200, grid.text
    assert "笔数" in grid.text and "37" in grid.text


def test_formal_field_change_preserves_siblings_and_reports_qualified_references(service):
    client, target, _, _ = service
    before = capture(target)
    spec, result = review(service, kind="edit-field", field="memo", change="alias", value="新备注")
    assert result.status_code == 200, result.text
    assert capture(target) == before
    assert confirm(client, spec, result.json()).json()["status"] == "done"
    only_alias = json.loads(before["data.json"])
    only_alias["field_aliases"]["新备注"] = only_alias["field_aliases"].pop("旧备注")
    assert json.loads((target / "data.json").read_bytes()) == only_alias
    assert (target / "metrics.json").read_bytes() == before["metrics.json"]

    spec, result = review(service, kind="edit-field", field="group", change="rename", value="new_group")
    assert result.status_code == 200, result.text
    assert any("metrics.metrics[0].field" in line for line in result.json()["impact"])
    accepted = confirm(client, spec, result.json())
    assert accepted.json()["status"] == "done" and accepted.json()["result"]["renamedRefs"] == 1
    data = json.loads((target / "data.json").read_bytes())
    assert data["field_aliases"]["原分组"] == "new_group"
    assert data["field_keys"] == {"new_group": "group"} and data["field_roles"] == {"units": "calculate"}
    metrics = json.loads((target / "metrics.json").read_bytes())
    assert metrics["metrics"][0]["field"] == "new_group.keyword"
    assert metrics["metrics"][1] == json.loads(before["metrics.json"])["metrics"][1]
    assert (target / "report.json").read_bytes() == before["report.json"]


def test_formal_rename_rejects_ambiguous_expression_without_writing(service):
    _, target, _, _ = service
    part = target / "metrics.json"
    document = json.loads(part.read_bytes())
    document["metrics"][0]["formula"] = "lower(group)"
    part.write_text(json.dumps(document), encoding="utf-8")
    before = capture(target)
    _, result = review(service, kind="edit-field", field="group", change="rename", value="new_group")
    assert result.status_code == 409 and "自定义字段引用" in result.text
    assert capture(target) == before
