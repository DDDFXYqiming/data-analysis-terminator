from copy import deepcopy
import importlib
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from terminator.analysis.result_store import ResultKey, ResultStore
from terminator.api import ledger_header_review
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile


PROFILE = "ledger_header_review"
PREVIEW = f"/api/profiles/{PROFILE}/ledgers/dry-run"


def sheet(name, rows="items", key="count"):
    return {"metric": "m", "sheets": [{"sheet_name": name, "rows": rows, "limit": 1,
            "strict_row_source": True, "columns": [{"key": key, "label": "表头"}]}]}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    api = importlib.import_module("terminator.api.app")
    root = tmp_path / "profiles"
    profile = root / PROFILE
    profile.mkdir(parents=True)
    baseline = {"old": sheet("现有台账")}
    write_profile(profile, {
        "data": {"adapter": "excel", "es_index": "isolated_test"},
        "metrics": {"metrics": [{"id": "m", "module": "terms_distribution", "field": "code"}]},
        "report": {"title": "独立批建预检", "chapters": []},
        "render": {"ledgers": baseline},
    })
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(api, "PROFILES_DIR", root)
    state = {"revision": "data-a", "cached": None, "calls": [], "fixture": {
        "items": [{"key": "SAMPLE_PRIVATE_CELL", "count": 3}, {"key": "other", "count": 2}],
        "empty": [], "partial": [], "rowset_coverage": {"partial": "limited"},
        "complete": True, "approximate": False,
    }}
    monkeypatch.setattr(ResultStore, "key", lambda self: ResultKey(state["revision"], None))
    monkeypatch.setattr(ResultStore, "load", lambda self, key: state["cached"])

    def trial(profile, metric, **kwargs):
        state["calls"].append(metric["id"])
        return deepcopy(state["fixture"])

    monkeypatch.setattr(api.modules, "run_metric_preview", trial)
    return api, TestClient(api.create_app()), profile, baseline, state


def revision(client):
    return client.get(f"/api/profiles/{PROFILE}/ledgers").json()["revision"]


def check(client, configs, mode="snapshot", **extras):
    res = client.post(PREVIEW, json={"config": configs, "headerReviewMode": mode,
                      "profileRevision": revision(client), "reviewKey": uuid4().hex, **extras})
    assert res.status_code == 200, res.text
    return res.json()


def review(client, baseline, drafts, token):
    spec = {"kind": "ledgers", "profile": PROFILE, "ledgers": {**baseline, **drafts},
            "requestId": uuid4().hex, "revision": revision(client)}
    if token is not None:
        spec["headerReviews"] = [{"token": token, "keys": list(drafts)}]
    return spec, client.post("/api/operations/review", json=spec)


def confirm(client, spec, approval):
    return client.post(f"/api/operations/{approval['id']}/confirm",
                       data={"proof": approval["proof"], "request": json.dumps(spec)})


def test_snapshot_does_not_scan_and_explicit_live_runs_once_per_metric_without_returning_values(setup):
    _, client, _, _, state = setup
    configs = {"a": sheet("明确为空", "empty"), "b": sheet("只返部分", "partial"), "c": sheet("限量")}
    result = check(client, configs)
    assert not state["calls"] and "headerReviewToken" not in result
    assert all("没有当前已核实快照" in row["error"] for row in result["sheets"])

    actual = check(client, configs, "live")
    assert state["calls"] == ["m"] and actual["headerReviewToken"]
    assert all("rows" not in row for row in actual["sheets"]) and "SAMPLE_PRIVATE_CELL" not in str(actual)
    empty, partial, restricted = actual["sheets"]
    assert empty["exportScope"]["upstream"] == "declared" and empty["totalRows"] == 0
    assert partial["exportScope"]["upstream"] == "limited" and partial["totalRows"] == 0
    assert restricted["totalRows"] == restricted["exportScope"]["remaining"] == 1

    state["cached"] = {"m": state["fixture"]}
    cached = check(client, configs)
    assert state["calls"] == ["m"] and cached["headerReviewToken"]
    assert cached["sheets"] == actual["sheets"]
    for bad_config in (sheet("列删除", key="retired"), sheet("行集删除", rows="retired")):
        rejected = check(client, {"bad": bad_config})
        assert "headerReviewToken" not in rejected
    state["cached"]["m"] = {**state["fixture"]}
    state["cached"]["m"].pop("complete")
    ambiguous = check(client, {"a": sheet("覆盖未知且未命中", "empty")})
    assert ambiguous["sheets"][0]["exportScope"]["upstream"] == "unknown"

    ordinary = client.post(PREVIEW, json={"config": {"old": sheet("原表", key="key")}})
    assert ordinary.json()["sheets"][0]["rows"] == [["SAMPLE_PRIVATE_CELL"]]
    assert "headerReviewToken" not in ordinary.json()


def test_review_token_cannot_be_reused_for_edited_candidates_or_after_source_changes(setup):
    _, client, profile, baseline, state = setup
    state["cached"] = {"m": state["fixture"]}
    drafts = {"a": sheet("待保存")}
    receipt = check(client, drafts)["headerReviewToken"]
    before = (profile / "render.yaml").read_bytes()
    edited = deepcopy(drafts)
    edited["a"]["sheets"][0]["limit"] = 2
    for invalid_drafts, token in [(edited, receipt), (drafts, "2"*32)]:
        _, denied = review(client, baseline, invalid_drafts, token)
        assert denied.status_code == 409
    verified = check(client, drafts, "verify", headerReviewToken=receipt)
    assert verified["sheets"] == []
    spec, valid = review(client, baseline, drafts, receipt)
    assert valid.status_code == 200, valid.text
    state["revision"] = "data-b"
    stale = confirm(client, spec, valid.json())
    assert stale.status_code == 409 and (profile / "render.yaml").read_bytes() == before
    with pytest.MonkeyPatch.context() as monkeypatch:
        monotonic = ledger_header_review.monotonic
        token = check(client, drafts)["headerReviewToken"]
        monkeypatch.setattr(ledger_header_review, "monotonic", lambda: monotonic() + 1801)
        assert review(client, baseline, drafts, token)[1].status_code == 409

    # Old manual saves do not depend on an import proof.
    regular = {"manually_added": sheet("普通新增")}
    spec, ordinary = review(client, baseline, regular, None)
    assert ordinary.status_code == 200
    assert confirm(client, spec, ordinary.json()).status_code == 200
    assert read_profile(str(profile))["render"]["ledgers"] == {**baseline, **regular}


def test_source_changes_between_confirmation_and_atomic_replace_leaves_file_intact(setup, monkeypatch):
    api, client, profile, baseline, state = setup
    state["cached"] = {"m": state["fixture"]}
    drafts = {"a": sheet("待保存")}
    token = check(client, drafts)["headerReviewToken"]
    before = (profile / "render.yaml").read_bytes()
    spec, approval = review(client, baseline, drafts, token)
    assert approval.status_code == 200
    real = api.profiles_io.write_profile

    def change_before_replace(target, body, *, before_replace):
        state["revision"] = "data-changed-immediately-before-write"
        return real(target, body, before_replace=before_replace)

    with monkeypatch.context() as m:
        m.setattr(api.profiles_io, "write_profile", change_before_replace)
        assert confirm(client, spec, approval.json()).status_code == 409
    assert (profile / "render.yaml").read_bytes() == before
    token = check(client, drafts)["headerReviewToken"]
    spec, approval = review(client, baseline, drafts, token)
    assert confirm(client, spec, approval.json()).status_code == 200
    assert read_profile(str(profile))["render"]["ledgers"] == {**baseline, **drafts}
    assert token.encode() not in (profile / "render.yaml").read_bytes()


def test_header_replacement_preserves_source_and_blocks_a_protected_sheet_before_review(setup):
    from terminator.api.ledger_header_review import validate_replacements
    from fastapi import HTTPException

    _, client, profile, _, state = setup
    state["cached"] = {"m": state["fixture"]}
    saved = {"editable": sheet("可替换"), "linked": sheet("正文绑定")}
    render = {"ledgers": saved, "content_templates": {"sections": {"body": {"blocks": [
        {"type": "table", "verify_with_ledger": "正文绑定"}]}}}}
    write_profile(profile, {"render": render})
    good, bad = (deepcopy(saved[key]) for key in ("editable", "linked"))
    good["sheets"][0]["columns"][0]["label"] = "更新后"
    bad["sheets"][0]["columns"][0]["label"] = "不能更新"
    original = (profile / "render.yaml").read_bytes()
    cfg = {"editable": good, "linked": bad}
    blocked = client.post(PREVIEW, json={"config": cfg, "headerReviewMode": "snapshot",
                         "profileRevision": revision(client)})
    assert blocked.status_code == 409 and "正文绑定" in blocked.text
    assert (profile / "render.yaml").read_bytes() == original
    changed_scope = deepcopy(good)
    changed_scope["sheets"][0]["limit"] = 2
    with pytest.raises(HTTPException, match="只允许替换列"):
        validate_replacements(render, {"editable": changed_scope})

    token = check(client, {"editable": good})["headerReviewToken"]
    spec, approval = review(client, saved, {"editable": good}, token)
    assert approval.status_code == 200, approval.text
    assert confirm(client, spec, approval.json()).status_code == 200
    result = read_profile(str(profile))["render"]["ledgers"]
    assert list(result) == ["editable", "linked"] and result == {"editable": good, "linked": saved["linked"]}


def test_replacement_guard_resolves_the_explicit_cross_check_sheet_id():
    from copy import deepcopy
    from fastapi import HTTPException
    from terminator.api.ledger_header_review import validate_replacements

    source={"sheet_name":"显示名可改","rows":"items","columns":[{"key":"n"}],"reconciliation_id":"sheet_target"}
    candidate={"metric":"m","sheets":[deepcopy(source)]}
    candidate["sheets"][0]["columns"]=[{"key":"v"}]
    rule={"actual":{"kind":"combine","terms":[{"table":"sheet_target","kind":"rows"}]}}
    render={"ledgers":{"source":{"metric":"m","sheets":[source]},
                       "anchor":{"metric":"n","sheets":[{"sheet_name":"核对源","reconciliation":[rule]}]}}}
    with pytest.raises(HTTPException,match="勾稽使用"):
        validate_replacements(render,{"source":candidate})
    rule["actual"]["terms"][0]["table"]="another_sheet"
    validate_replacements(render,{"source":candidate})
