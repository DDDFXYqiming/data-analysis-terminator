from copy import deepcopy
import importlib
import json
import stat
from uuid import uuid4

from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from terminator.api.ledger_transfer import ledger_transfer_options, plan_ledger_transfer
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile, report_spec_from_profile
from terminator.render.artifact_readback import prepare_artifacts
from terminator.render.xlsx_ledger import preview_sheet, render_ledger

from tests.test_ledger_ranges_733 import fixture_parts as base_parts

NAME = "O'Brien 迁移表"
COLS = [{"key": "count", "label": "数值"}, {"key": "code", "label": "原编号"}]
DATA = {"metric_results": {"m": {"items": [
    {"code": "0001", "count": 1}, {"code": "0002", "count": 3},
    {"code": "0003", "count": 4}, {"code": "0004", "count": 2},
    {"code": "0005", "count": 4}, {"code": "0006", "count": 1}, {"code": "X012", "count": 99},
]}}}


def fixture_parts():
    cfg = base_parts()
    cfg["report"]["title"] = "独立台账迁移合成验收"
    cfg["report"]["chapters"][0]["sections"].append(
        {"id": "original", "title": "原挂靠小节", "renderer": "table_section", "metrics": ["m"]},
    )
    body = cfg["render"]["content_templates"]["sections"]["s"]["blocks"][0]
    body.update({"title": "正文对照", "limit": 1, "verify_with_ledger": NAME, "columns": COLS,
                 "table_order": {"key": "code", "direction": "desc"},
                 "row_filter": {"key": "code", "op": "contains", "value": "0005"}})
    cfg["render"]["ledgers"]["complete"]["sheets"] = [
        {"sheet_name": "既有台账", "rows": "items", "columns": COLS, "limit": 1},
        # Make the continuation generator skip an occupied name.
        {"sheet_name": NAME + " (续2)", "rows": "items", "columns": COLS, "limit": 1},
    ]
    cfg["render"]["content_templates"]["sections"]["original"] = {"blocks": [
        {"type": "table", "title": "原表格块", "metric": "m", "rows": "items", "columns": COLS,
         "row_filter": {"key": "code", "op": "contains", "value": "000"},
         "table_order": {"key": "code", "direction": "desc"},
         "limit": 5, "page_rows": 2, "ledger_only": True, "ledger_append": True, "ledger_sheet": NAME},
    ]}
    return cfg


def _read(path):
    with path.open("rb") as stream:
        book = load_workbook(stream)
        pages = {sheet.title: list(sheet.values) for sheet in book if sheet.title != "目录"}
        directory = {cell.hyperlink.location: tuple(book["目录"].cell(cell.row, col).value for col in (7, 9))
                     for cell in book["目录"]["A"][1:]}
        return pages, directory


def test_transfer_keeps_actual_order_cells_and_bound_pages_even_without_old_section(tmp_path):
    cfg = fixture_parts()
    before_contents = deepcopy(cfg)
    changed, result = plan_ledger_transfer(cfg, "original", 0)
    before, after, detached = (tmp_path / name for name in ("before.xlsx", "after.xlsx", "detached.xlsx"))
    render_ledger(DATA, cfg["render"], before, full_profile=cfg)
    assert cfg == before_contents
    independent = {"render": changed, **{k: v for k, v in cfg.items() if k != "render"}}
    render_ledger(DATA, changed, after, full_profile=independent)
    sheet = changed["ledgers"][result["key"]]["sheets"][0]
    assert sheet["table_order"] == {"key": "code", "direction": "desc"}
    assert sheet["page_rows"] == 2 and changed["content_templates"]["sections"]["original"]["blocks"] == []
    # X012 sorts before all numeric IDs under the configured descending order, but is filtered out.
    assert preview_sheet(DATA["metric_results"]["m"], sheet) == (["数值", "原编号"], [
        [1, "0006"], [4, "0005"], [2, "0004"], [4, "0003"], [3, "0002"],
    ])
    pages, links = _read(before)
    assert list(pages) == ["既有台账", NAME + " (续2)", NAME, NAME + " (续3)", NAME + " (续4)"]
    assert _read(after) == (pages, links)
    assert links["'O''Brien 迁移表 (续3)'!A1"] == (2, "1.2 原挂靠小节")
    assert links["'O''Brien 迁移表 (续4)'!A1"] == (1, "1.2 原挂靠小节")
    bound = prepare_artifacts(independent, report_spec_from_profile(independent), DATA)
    assert len(bound.tables) == 1 and bound.tables[0].pair.sheet_page_rows == 2
    expected = bound.tables[0]
    assert expected.sheet_rows == [[1, "0006"], [4, "0005"], [2, "0004"], [4, "0003"], [3, "0002"]]
    independent["report"]["chapters"][0]["sections"].pop()
    changed["content_templates"]["sections"].pop("original")
    render_ledger(DATA, changed, detached, full_profile=independent)
    assert _read(detached)[0] == pages
    assert _read(detached)[1]["'O''Brien 迁移表'!A1"] == (2, "1.1 覆盖窗口")


def test_transfer_refuses_shared_invalid_or_out_of_order_sources():
    cfg = fixture_parts()
    blocks = cfg["render"]["content_templates"]["sections"]["original"]["blocks"]
    first = deepcopy(blocks[0])
    blocks[0]["province_column"] = {"metric": "unknown"}
    with pytest.raises(ValueError, match="专用"):
        plan_ledger_transfer(cfg, "original", 0)
    blocks[:] = [first, {**first, "ledger_sheet": "后来"}]
    with pytest.raises(ValueError, match="顺序"):
        plan_ledger_transfer(cfg, "original", 1)
    cfg["render"]["ledgers"]["complete"]["sheets"][0]["sheet_name"] = NAME.swapcase()
    assert "同名" in ledger_transfer_options(cfg)[0]["reason"]
    with pytest.raises(ValueError, match="同名"):
        plan_ledger_transfer(cfg, "original", 0)
    blocks[0] = {"type": "row", "blocks": [first]}
    with pytest.raises(ValueError, match="并排"):
        plan_ledger_transfer(cfg, "original", 0)


def test_transfer_review_cancel_write_failure_and_stale_revision_are_nonmutating(tmp_path, monkeypatch):
    app = importlib.import_module("terminator.api.app")
    from terminator.data import revisions

    root = tmp_path / "profiles"
    profile = root / "ledger_move"
    profile.mkdir(parents=True)
    write_profile(profile, fixture_parts())
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(app, "PROFILES_DIR", root)
    client = TestClient(app.create_app())
    target = profile / "render.yaml"
    target.chmod(0o640)
    old = target.read_bytes()
    fake_ops = client.get("/api/profiles/ledger_move/ledgers/transfers")
    assert fake_ops.status_code == 200 and fake_ops.json()["candidates"][0]["sheet"] == NAME

    def review(revision=None):
        req = {"kind": "move-ledger-table", "profile": "ledger_move", "requestId": uuid4().hex,
               "revision": revision or client.get("/api/profiles/ledger_move/ledgers/transfers").json()["revision"],
               "section": "original", "index": 0}
        res = client.post("/api/operations/review", json=req)
        assert res.status_code == 200, res.text
        return req, res.json()

    def confirm(req, ticket):
        return client.post("/api/operations/" + ticket["id"] + "/confirm",
                           data={"proof": ticket["proof"], "request": json.dumps(req)})

    req, ticket = review()
    reject = client.post("/api/operations/" + ticket["id"] + "/reject", json={"proof": ticket["proof"]})
    assert reject.json()["status"] == "rejected" and confirm(req, ticket).json()["status"] == "rejected"
    assert (profile / "render.yaml").read_bytes() == old

    req, ticket = review()

    def failed_write(*_, **__):
        raise OSError("simulated atomic replacement failure")

    with monkeypatch.context() as m:
        m.setattr(revisions, "atomic_write", failed_write)
        failed = confirm(req, ticket)
        assert failed.status_code == 500 and "原配置保留" in failed.text
    assert (profile / "render.yaml").read_bytes() == old

    req, ticket = review()
    render = read_profile(str(profile))["render"]
    render["ledger_filename"] = "changed.xlsx"
    write_profile(profile, {"render": render})
    changed = (profile / "render.yaml").read_bytes()
    stale = confirm(req, ticket)
    assert stale.status_code == 409
    assert (profile / "render.yaml").read_bytes() == changed

    req, ticket = review()
    real_atomic = revisions.atomic_write
    external = read_profile(str(profile))["render"]
    external["ledger_filename"] = "external.xlsx"

    def change_immediately_before_rename(path, *chunks, before_replace=None):
        write_profile(profile, {"render": external})
        real_atomic(path, *chunks, before_replace=before_replace)

    with monkeypatch.context() as m:
        m.setattr(revisions, "atomic_write", change_immediately_before_rename)
        assert confirm(req, ticket).status_code == 409
    assert read_profile(str(profile))["render"]["ledger_filename"] == "external.xlsx"
    assert client.get("/api/profiles/ledger_move/ledgers/transfers").json()["candidates"][0]["sheet"] == NAME

    req, ticket = review()
    done = confirm(req, ticket)
    assert done.status_code == 200 and done.json()["status"] == "done", done.text
    assert done.json()["result"]["written"] == ["render.yaml"]
    assert confirm(req, ticket).json()["status"] == "done"
    assert client.get("/api/profiles/ledger_move/ledgers/transfers").json()["candidates"] == []
    saved = read_profile(str(profile))["render"]
    assert saved["ledger_filename"] == "external.xlsx"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert saved["content_templates"]["sections"]["original"]["blocks"] == []
    assert saved["ledgers"][NAME]["sheets"][0]["rows"] == "items"
