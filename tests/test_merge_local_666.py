import importlib
import json
from contextlib import closing
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from terminator.api.analysis_setup import AnalysisSetup, starter
from terminator.data import dataset


def setup_profile(root, keys):
    root.mkdir(parents=True)
    fields = ["ticket", "status", "branch", "month"]
    data = dict(adapter="field_pool", engine="duckdb", dataset_id=dataset.new_id(),
                required_fields=fields, field_types=dict.fromkeys(fields, "string") | {"month": "date"})
    parts = starter(root.name, "工单月报", data, "status", AnalysisSetup(identity_fields=keys, time_field="month"),
                    {"html": [{"key": "page", "filename": "tickets.html"}],
                     "markdown": [{"key": "md", "filename": "tickets.md"}]})
    for name, value in parts.items():
        (root / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    return data


HEADER = "ticket,status,branch,month"
INITIAL = "001,处理中,甲,2026-01-01\n002,已完成,乙,2026-01-02"
NEXT = "001,已完成,丁,2026-02-01\n003,处理中,丙,2026-02-02"


def csv(rows):
    return (HEADER + "\n" + rows + "\n").encode()


def mixed():
    stream = BytesIO()
    rows = NEXT.splitlines()
    with ZipFile(stream, "w") as archive:
        book = Workbook()
        book.active.append(HEADER.split(","))
        book.active.append(rows[0].split(","))
        binary = BytesIO()
        book.save(binary)
        archive.writestr("first.xlsx", binary.getvalue())
        archive.writestr("next.csv", csv(rows[1]))
    return stream.getvalue()


def review(client, file, selected=None):
    head = client.post("/api/profiles/tickets/import/headers", files={"file": file})
    assert head.status_code == 200, head.text
    doc = head.json()
    spec = dict(kind="import", profile="tickets", requestId=uuid4().hex, recreate=False,
                mapping={k: k for k in doc["headers"]}, mergeFields=["status"] if selected is None else selected,
                **{k: doc[k] for k in ("revision", "sha256", "archiveToken", "filename") if k in doc})
    raw = json.dumps(spec)
    response = client.post("/api/operations/review-merge", data={"request": raw}, files={"file": file})
    assert response.status_code == 200, response.text
    ticket = response.json()
    return ticket, dict(data={"request": raw, "proof": ticket["proof"]},
                        files=None if spec.get("archiveToken") else {"file": file})


@pytest.mark.parametrize("archive", [False, True])
def test_review_publish_retry(tmp_path, monkeypatch, archive):
    app = importlib.import_module("terminator.api.app")
    root = tmp_path / "profiles" / "tickets"
    data = setup_profile(root, ["ticket"])
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(app, "PROFILES_DIR", root.parent)
    monkeypatch.setattr(app.modules, "es_reachable", lambda *_: pytest.fail("unexpected ES"))
    file = ("rows.zip", mixed()) if archive else ("rows.csv", csv(NEXT))
    with TestClient(app.create_app()) as client:
        initial = client.post("/api/profiles/tickets/import", files={"file": ("start.csv", csv(INITIAL))})
        assert initial.status_code == 200, initial.text
        original = dataset.current(root, data)
        cancelled, _ = review(client, file)
        assert client.post(f"/api/operations/{cancelled['id']}/reject",
                           json={"proof": cancelled["proof"]}).json()["status"] == "rejected"
        ticket, params = review(client, file)
        assert "新增 1 条、更新 1 条、相同或重复跳过 0 条，保留未匹配 1 条，共 3 条" in ticket["impact"][-1]
        assert dataset.current(root, data) == original
        url = f"/api/operations/{ticket['id']}/confirm"
        result = client.post(url, **params)
        assert result.status_code == 200, result.text
        assert result.json()["result"]["dataset"]["mode"] == "merge"
        assert client.post(url, **params).json()["status"] == "done"
        assert dataset.current(root, data).version == 2
        again, params = review(client, file)
        assert "相同或重复跳过 2 条" in again["impact"][-1]
        result = client.post(f"/api/operations/{again['id']}/confirm", **params)
        assert result.json()["result"]["skipped"] == 2
        snap = dataset.current(root, data)
        assert snap.version == 2
        assert result.json()["result"]["dataset"]["version"] == 2
        assert dataset.append_parent(snap) is None
        with closing(dataset.connect(snap.path)) as conn:
            assert conn.execute("SELECT c0,c1,c2 FROM records ORDER BY c0").fetchall() == [
                ("001", "已完成", "甲"), ("002", "已完成", "乙"), ("003", "处理中", "丙")]
        with closing(dataset.connect(original.path)) as conn:
            assert conn.execute("SELECT count(*) FROM records WHERE c1='处理中'").fetchone() == (1,)


def test_combined_keys_fail_closed(tmp_path):
    root = tmp_path / "profiles" / "tickets"
    data = setup_profile(root, ["ticket", "branch"])
    file = tmp_path / "a.csv"

    def load(rows, version, fields):
        file.write_bytes(csv(rows))
        return dataset.import_local(root, data, file, replace=False, expected=version, merge_fields=fields)

    load(INITIAL, 0, None)
    for rows in [NEXT + "\n" + NEXT.replace("已完成", "处理中"), NEXT.replace("001", "")]:
        with pytest.raises(ValueError):
            load(rows, 1, ["status"])
        assert dataset.current(root, data).version == 1
    stats = load(NEXT + "\n" + NEXT, 1, ["status"])
    assert (stats["added"], stats["skipped"]) == (2, 2)
    with pytest.raises(ValueError, match="版本已变化"):
        load(INITIAL, 1, ["status"])
    with pytest.raises(ValueError, match="重复"):
        load(NEXT, 2, None)

    with dataset._writer(dataset.directory(root, data)):
        with pytest.raises(ValueError, match="正在更新"):
            load(INITIAL, 2, ["status"])
    assert load(INITIAL.replace("处理中", ""), 2, ["status"])["updated"] == 1
    snap = dataset.current(root, data)
    assert snap.rows == 4 and dataset.append_parent(snap) is None
    with closing(dataset.connect(snap.path)) as conn:
        assert conn.execute("SELECT c1 FROM records WHERE c0='001' AND c2='甲'").fetchone()[0] in ("", None)
