import importlib

import pytest
from fastapi.testclient import TestClient

from terminator.api import operations, profile_sources
from terminator.api.analysis_setup import validate_binding
from terminator.config import settings as runtime_settings
from terminator.config.settings import Settings


def _fake_es(monkeypatch, configured="permitted-source", actual=None):
    setting = lambda: Settings(ES_INDEX="default-routing-only", ES_PROFILE_BIND_INDEX=configured, _env_file=None)
    monkeypatch.setattr(profile_sources, "get_settings", setting)
    monkeypatch.setattr(runtime_settings, "get_settings", setting)
    requests = []

    class Client:
        indices = None

        def __init__(self):
            self.indices = self

        def __enter__(self):
            requests.append("connect")
            return self

        def __exit__(self, *args):
            pass

        def options(self, **kwargs):
            return self

        def get_mapping(self, *, index, expand_wildcards):
            requests.append(("mapping", index, expand_wildcards))
            return {(actual or index): {"mappings": {"properties": {
                "id": {"type": "keyword"}, "amount": {"type": "scaled_float"},
                "event_at": {"type": "date"}, "message": {"type": "text"},
                "ignored.name": {"type": "keyword"}, "unindexed": {"type": "keyword", "index": False},
                "nested": {"type": "nested"}, "runtime": {"type": "alias", "path": "id"},
            }}}}

        def count(self, *, index, query):
            requests.append(("count", index, query))
            return {"count": 0, "_shards": {"total": 1, "successful": 1, "failed": 0}}

    monkeypatch.setattr(profile_sources, "create_es_client", lambda settings: Client())
    from terminator import agent_core
    monkeypatch.setattr(agent_core, "create_es_client", lambda settings: Client())
    return requests


@pytest.fixture
def api(tmp_path, monkeypatch):
    module = importlib.import_module("terminator.api.app")
    root = tmp_path / "profiles"
    root.mkdir()
    monkeypatch.setattr(module, "PROFILES_DIR", root)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    return TestClient(module.create_app()), root


def test_new_profile_requires_explicit_exact_source_grant_before_any_es_call(api, monkeypatch):
    client, profiles = api
    log = _fake_es(monkeypatch)
    endpoint = "/api/profile-sources/existing-index/check"
    for value, code in [("some-other-private-index", 403), ("permitted-*", 400),
                        ("permitted-source,other", 400), (".security", 400)]:
        assert client.post(endpoint, json={"index": value}).status_code == code
    assert client.post(endpoint, json={"index": "permitted-source", "url": "http://ignored"}).status_code == 422
    assert client.post("/api/profiles", json={"name": "denied", "engine": "elasticsearch",
                                             "existing_index": "another-index",
                                             "fields": [{"name": "id", "type": "keyword"}]}).status_code == 403
    assert log == [] and list(profiles.iterdir()) == []
    monkeypatch.setattr(profile_sources, "get_settings", lambda: Settings(ES_INDEX="example", _env_file=None))
    assert client.post(endpoint, json={"index": "example"}).status_code == 403
    assert log == []


def test_read_only_existing_index_rechecked_before_binding_and_copy_inherits(api, monkeypatch):
    client, root = api
    log = _fake_es(monkeypatch)
    response = client.post("/api/profile-sources/existing-index/check", json={"index": "permitted-source"})
    assert response.status_code == 200
    assert response.json() == {"index": "permitted-source", "fields": [
        {"name": "amount", "type": "number", "role": "calculate"},
        {"name": "event_at", "type": "datetime", "role": "calculate"},
        {"name": "id", "type": "keyword", "role": "display"},
        {"name": "message", "type": "text", "role": "display"},
    ]}
    payload = {"name": "readable", "title": "虚构连接", "engine": "elasticsearch",
               "existing_index": "permitted-source",
               "fields": [{"name": "id", "type": "keyword"}]}
    changed = {**payload, "fields": [{"name": "id", "type": "number"}]}
    assert client.post("/api/profiles", json=changed).status_code == 409
    assert not (root / "readable").exists()
    assert client.post("/api/profiles", json=payload).status_code == 200
    assert log.count(("count", "permitted-source", {"match_none": {}})) == 3
    detail = client.get("/api/profiles/readable").json()
    data = detail["parts"]["data"]
    assert data["es_index"] == "permitted-source" and data["connected_read_only"] is True
    assert data["engine"] == "elasticsearch" and "dataset_id" not in data
    with pytest.raises(ValueError, match="仅供读取"):
        operations.import_identity(data, recreate=True, append_by_content=False)
    with pytest.raises(ValueError, match="不能切换"):
        validate_binding({"data": {**data, "connected_read_only": False}}, data)
    assert client.post("/api/profiles", json={"name": "copied", "from": "readable"}).status_code == 200
    copy = client.get("/api/profiles/copied").json()["parts"]["data"]
    assert copy == data


def test_alias_resolution_fails_before_reading_concrete_target(api, monkeypatch):
    client, _ = api
    log = _fake_es(monkeypatch, actual="hidden-different-index")
    result = client.post("/api/profile-sources/existing-index/check", json={"index": "permitted-source"})
    assert result.status_code == 403
    assert "hidden-different-index" not in result.text
    assert log == ["connect", ("mapping", "permitted-source", "none")]


def test_blank_profile_is_not_bound_to_deployment_es_default(api, monkeypatch):
    c,_ = api
    log = _fake_es(monkeypatch, configured=None)
    created = c.post("/api/profiles", json={"name":"unbound_local", "title":"空白草稿", "engine":"duckdb"})
    assert created.status_code == 200, created.text
    part = c.get("/api/profiles/unbound_local").json()["parts"]["data"]
    assert part["engine"] == "duckdb" and part["adapter"] == "field_pool" and part["required_fields"] == []
    assert part.get("dataset_id") and not part.get("es_index")
    assert log == []


def test_saved_connection_requires_live_grant_and_concrete_target(api, monkeypatch):
    c,_ = api
    _fake_es(monkeypatch)
    data={"name":"revocable_es", "title":"可撤回索引", "engine":"elasticsearch",
          "existing_index":"permitted-source", "fields":[{"name":"id", "type":"keyword"}]}
    assert c.post("/api/profiles", json=data).status_code == 200
    for configured,actual in ((None,None),("permitted-source","not-permitted")):
        log = _fake_es(monkeypatch, configured=configured, actual=actual)
        assert c.get("/api/reports/preview?profile=revocable_es&structure=true").status_code == 403
        assert c.post("/api/profiles", json={"name":"copy_revoked","from":"revocable_es"}).status_code == 403
        assert c.post("/api/reports/run", json={"profile":"revocable_es"}).status_code == 403
        trial = c.post("/api/metrics/preview", json={"profile": "revocable_es", "metric": {
            "module": "aggregate", "measures": [{"key":"records", "op":"count"}],
        }})
        assert trial.status_code == (400 if configured is None else 403), trial.text
        assert "data" not in trial.json()
        if configured is None:
            assert log == []


def test_migration_preserves_exact_scalar_types_and_original_key():
    from datetime import datetime, timedelta, timezone
    from terminator.api.migration_rows import convert, prove, serial

    utc = datetime(2026, 1, 1, 3, 0, 0, 123000)
    assert convert("2025-12-31T22:00:00.123-05:00", "datetime", "+08:00") == utc
    assert serial(utc) == "2026-01-01T03:00:00.123000Z"
    assert convert("0004", "string", "UTC") == "0004"
    assert convert(391, "integer", "UTC") == 391
    assert convert("2025-12-31", "date", "UTC").year == 2025
    assert serial(datetime(2026,1,1,tzinfo=timezone(timedelta(hours=8)))) == "2026-01-01T00:00:00+08:00"
    rows = [{"id": "0004", "amount": 3}, {"id": "0005", "amount": 0}]
    assert prove(rows, ["id"])[1] == prove(reversed(rows), ["id"])[1]
    assert prove(rows[:1], ["id"])[1] != prove(rows, ["id"])[1]
    with pytest.raises(ValueError, match="记录标识"):
        prove([rows[0], rows[0]], ["id"])
    with pytest.raises(ValueError, match="毫秒"):
        convert("2026-01-02T00:00:00.000001Z", "datetime", "UTC")
    for value in (True, "001", 2147483648):
        with pytest.raises(ValueError, match="字段类型"):
            convert(value, "integer", "UTC")


def test_migration_compares_business_values_not_backend_identity():
    from terminator.api.migration_candidate import _numeric_proof

    rows = {"items": [{"value": 3}], "groups": 1, "total": 3, "units": {"value": "元"}}
    def proof(**kw): return _numeric_proof({"out": {**rows, **kw}})
    assert proof(engine="elasticsearch", version=None) == proof(engine="duckdb", version=1, datasetId="internal")
    assert proof(items=[{"value": 0}]) != proof()
    assert proof(units={"value": "件"}) != proof()
    assert proof(total=4) != proof()


def test_migration_never_exposes_hidden_candidate_or_allows_unsafe_target(api):
    c,_ = api
    payload = {"name": "from_local", "title": "合成方案", "engine": "duckdb",
               "fields": [{"name": "id", "type": "keyword"}]}
    assert c.post("/api/profiles", json=payload).status_code == 200
    check = c.post("/api/profile-migration/from_local/check", json={"mode": "copy"}).json()
    assert not check["canVerify"] and not check["token"]
    assert {row["key"] for row in check["findings"] if row["status"] == "blocked"} >= {"key", "source", "target"}
    assert c.post("/api/profile-migration/from_local/activate", json={"token": "a"*32}).status_code == 409
    assert c.post("/api/profile-migration/from_local/prepare", json={"token": "a"*32, "targetName": "../target"}).status_code == 409
    assert c.post("/api/profile-migration/from_local/prepare", json={"token": "a"*32, "targetName": "target", "url": "x"}).status_code == 422
    assert c.get("/api/profiles").json()["profiles"][0]["name"] == "from_local"


def test_recovery_only_removes_its_own_local_copy_and_never_an_enabled_target(tmp_path):
    from terminator.api.migration_journal import CandidateJournal

    root = tmp_path / "profiles"
    root.mkdir()
    token = "a" * 32
    journal = CandidateJournal(root)
    key = "ds_" + "c" * 32
    owned = tmp_path / "data" / "datasets" / key
    owned.mkdir(parents=True)
    other = tmp_path / "data" / "datasets" / ("ds_" + "d" * 32)
    other.mkdir()
    (other / "keep").touch()
    record = {"source": "source", "target": "candidate", "phase": "staging", "dataset": key}
    with journal.lock(token):
        journal.write(token, record)
        journal.mark(owned, token)
        (owned / "synthetic-file").touch()
    after_restart = CandidateJournal(root)
    assert list(after_restart.list("other")) == []
    assert list(after_restart.list("source")) == [(token, record)]
    with after_restart.lock(token):
        assert after_restart.cleanup(token, record) == "cancelled"
    assert not owned.exists() and (other / "keep").exists()
    owned.mkdir()
    (owned / "keep").touch()
    target = root / "candidate"
    target.mkdir()
    after_restart.mark(target, token)
    with after_restart.lock(token):
        after_restart.write(token, {**record, "phase": "activating"})
        assert after_restart.cleanup(token, record) == "enabled"
    assert target.is_dir() and (owned / "keep").exists()


def test_recovery_refuses_unowned_nonempty_local_copy(tmp_path):
    from terminator.api.migration_journal import CandidateJournal

    root = tmp_path / "profiles"
    root.mkdir()
    token = "b" * 32
    key = "ds_" + "d" * 32
    unrelated = tmp_path / "data" / "datasets" / key
    unrelated.mkdir(parents=True)
    keep = unrelated / "keep"
    keep.touch()
    journal = CandidateJournal(root)
    record = {"source": "from", "target": "target", "phase": "staging", "dataset": key}
    with journal.lock(token):
        journal.write(token, record)
        with pytest.raises(ValueError, match="无法证明"):
            journal.cleanup(token, record)
    assert keep.exists()
    assert journal.read(token) == record


def test_migration_preflight_resolves_saved_report_and_ledger():
    from terminator.api.analysis_setup import AnalysisSetup, starter
    from terminator.api.profile_migration import check_layout

    data = {"engine": "duckdb", "adapter": "field_pool", "required_fields": ["id"],
            "field_types": {"id": "keyword"}}
    cfg = starter("tickets", "工单", data, None, AnalysisSetup(identity_fields=["id"]), {})
    findings = check_layout(cfg, "elasticsearch")
    assert any(f.key == "metrics" and f.status == "ready" for f in findings)
    assert not [f for f in findings if f.status == "blocked"]


def test_candidate_proof_cannot_treat_equal_errors_or_missing_metrics_as_equivalent():
    from terminator.api.migration_candidate import _numeric_proof

    required = ("orders", "required_upstream")
    with pytest.raises(ValueError, match="缺失或计算失败"):
        _numeric_proof({"orders": {"sum": 8}}, required)
    with pytest.raises(ValueError, match="缺失或计算失败"):
        _numeric_proof({"orders": {"sum": 8}, "required_upstream": {"_error": "跳过模型"}}, required)
    assert _numeric_proof({"orders": {"sum": 0}}, ("orders",)) == {"orders": {"sum": 0}}


def test_restart_cleanup_checks_every_resource_first_and_retains_the_receipt(tmp_path):
    import json
    from terminator.api.migration_journal import CandidateJournal

    root = tmp_path / "profiles"
    root.mkdir()
    token = "a" * 32
    key = "ds_" + "e" * 32
    destination = tmp_path / "data" / "datasets" / key
    destination.mkdir(parents=True)
    (destination / "synthetic-copy").write_text("保留")
    journal = CandidateJournal(root)
    journal.mark(destination, token)
    record = {"source":"source", "target":"candidate", "phase":"staging", "dataset":key}
    with journal.lock(token):
        journal.write(token, record)
        staged = journal.base / token
        staged.mkdir()
        marker = staged / "unknown-owner"
        marker.touch()
        with pytest.raises(ValueError, match="无法证明"):
            journal.cleanup(token, record)
        assert (destination / "synthetic-copy").exists()
        assert journal.read(token) == record
        marker.unlink()
        journal.mark(staged, token)
        adopted = root / "other_foreign_profile"
        adopted.mkdir()
        data={"engine":"duckdb","dataset_id":key,"required_fields":[],"adapter":"field_pool"}
        (adopted / "data.json").write_text(json.dumps(data))
        with pytest.raises(ValueError, match="已被方案绑定"):
            journal.cleanup(token, record)
        assert (destination / "synthetic-copy").exists()
        assert journal.read(token) == record


def _create_blank_structure(client, root, name="first-draft"):
    from terminator.api.profiles_io import write_profile

    r = client.post("/api/profiles", json={"name": name, "engine": "duckdb", "title": "虚构空白蓝图"})
    assert r.status_code == 200, r.text
    target = root / name
    detail = client.get(f"/api/profiles/{name}").json()["parts"]
    write_profile(target, {
        "data": {**detail["data"], "required_fields": ["id"], "field_types": {"id": "keyword"}},
        "report": {**detail["report"], "heading_titles": "plain-v2", "chapters": [{
            "id": "intro", "number": 1, "title": "虚构章节", "sections": [{
                "id": "plain", "title": "虚构小节", "renderer": "table_section", "metrics": [],
            }],
        }]},
        "render": {**detail["render"], "content_templates": {
            "report_title": "虚构空白蓝图", "sections": {"plain": {"blocks": [
                {"type": "text", "metric": "", "text": "虚构静态说明"},
            ]}},
        }},
    })
    return target


def test_copy_saved_blank_structure_binds_only_explicit_index(api, monkeypatch):
    client, root = api
    calls = _fake_es(monkeypatch)
    target = _create_blank_structure(client, root)
    snapshot = {path.name: path.read_bytes() for path in target.iterdir()}
    check = client.get("/api/profile-sources/first-draft/blank-structure")
    assert check.status_code == 200, check.text
    summary = check.json()
    assert summary["chapterCount"] == summary["sectionCount"] == 1 and not calls
    body = {"name": "second-draft", "title": "虚构已连报告", "engine": "elasticsearch",
            "existing_index": "permitted-source", "fields": [{"name": "id", "type": "keyword"}],
            "blank_structure_copy": {"source": summary["profile"], "revision": summary["revision"]}}
    assert client.post("/api/profiles", json={**body, "existing_index": "ungranted"}).status_code == 403
    assert not calls and not (root / "second-draft").exists()
    wrong = {**body, "fields": [{"name": "message", "type": "text"}]}
    assert client.post("/api/profiles", json=wrong).status_code == 409
    assert not (root / "second-draft").exists()
    r = client.post("/api/profiles", json=body)
    assert r.status_code == 200, r.text
    assert {path.name: path.read_bytes() for path in target.iterdir()} == snapshot
    new = client.get("/api/profiles/second-draft").json()["parts"]
    assert new["report"]["title"] == "虚构已连报告"
    assert new["report"]["chapters"][0]["sections"][0]["title"] == "虚构小节"
    assert new["render"]["content_templates"]["sections"]["plain"]["blocks"][0]["text"] == "虚构静态说明"
    assert new["metrics"] == {"metrics": []}
    assert new["data"]["connected_read_only"] and new["data"]["es_index"] == "permitted-source"
    assert "dataset_id" not in new["data"] and "row_filters" not in new["data"]
    assert all(c[2] == {"match_none": {}} for c in calls if isinstance(c, tuple) and c[0] == "count")
    assert client.post("/api/profiles", json=body).status_code == 409


def test_copy_blank_structure_rejects_new_revision_or_unsuitable_source(api, monkeypatch):
    from terminator.api.profiles_io import write_profile
    from terminator.config.profile import read_profile
    from terminator.data import dataset

    client, root = api
    _fake_es(monkeypatch)
    target = _create_blank_structure(client, root)
    check = "/api/profile-sources/first-draft/blank-structure"
    summary = client.get(check).json()
    parts = read_profile(str(target))
    write_profile(target, {"report": {**parts["report"], "title": "刚编辑的标题"}})
    request = {"name": "stale-copy", "engine": "elasticsearch", "existing_index": "permitted-source",
               "fields": [{"name": "id", "type": "keyword"}], "blank_structure_copy": {
                   "source": "first-draft", "revision": summary["revision"],
               }}
    assert client.post("/api/profiles", json=request).status_code == 409
    assert not (root / "stale-copy").exists()
    write_profile(target, {"data": {**parts["data"], "row_filters": [{"field": "id", "op": "eq", "value": "A"}]}})
    result = client.get(check)
    assert result.status_code == 409 and "筛选" in result.json()["detail"]
    write_profile(target, {"data": parts["data"]})
    write_profile(target, {"metrics": {"metrics": [{"id": "x", "module": "count_total"}]}})
    result = client.get(check)
    assert result.status_code == 409 and "指标" in result.json()["detail"]
    write_profile(target, {"metrics": parts["metrics"]})
    dataset.publish_rows(target, parts["data"], {"id": "keyword"},
                         lambda: (1, iter([{"id": "A"}])), replace=True)
    result = client.get(check)
    assert result.status_code == 409 and "数据" in result.json()["detail"]
    assert not (root / "stale-copy").exists()


def test_blank_structure_rechecks_target_fields_before_returning_new_profile(api, monkeypatch):
    client, root = api
    _fake_es(monkeypatch)
    target = _create_blank_structure(client, root)
    proof = client.get("/api/profile-sources/first-draft/blank-structure").json()
    original = profile_sources.inspect_existing_index
    attempts = 0

    def checked(index):
        nonlocal attempts
        attempts += 1
        result = original(index)
        if attempts == 2:
            result.fields = [field for field in result.fields if field.name != "id"]
        return result

    monkeypatch.setattr(profile_sources, "inspect_existing_index", checked)
    before = {p.name: p.read_bytes() for p in target.iterdir()}
    response = client.post("/api/profiles", json={
        "name": "no-copy", "engine": "elasticsearch", "existing_index": "permitted-source",
        "fields": [{"name": "id", "type": "keyword"}],
        "blank_structure_copy": {"source": proof["profile"], "revision": proof["revision"]},
    })
    assert response.status_code == 409 and "创建时发生变化" in response.json()["detail"]
    assert attempts == 2 and not (root / "no-copy").exists()
    assert {p.name: p.read_bytes() for p in target.iterdir()} == before


def test_blank_structure_does_not_adopt_an_archive_or_custom_output(api):
    from terminator.api.profiles_io import write_profile
    from terminator.config.profile import read_profile
    from terminator.report_history import write_manifest

    client, root = api
    target = _create_blank_structure(client, root)
    endpoint = "/api/profile-sources/first-draft/blank-structure"
    report = read_profile(str(target))["report"]
    write_profile(target, {"report": {**report, "outputs": {"ledger": [{"filename": "fixed.xlsx"}]}}})
    blocked = client.get(endpoint)
    assert blocked.status_code == 409 and "定制输出" in blocked.json()["detail"]
    write_profile(target, {"report": report})
    archive = root.parent / "outputs" / "report_fixture"
    archive.mkdir(parents=True)
    write_manifest(archive, profile="unrelated")
    assert client.get(endpoint).is_success
    manifest = write_manifest(archive, profile=target.name)
    before = manifest.read_bytes()
    blocked = client.get(endpoint)
    assert blocked.status_code == 409 and "归档" in blocked.json()["detail"]
    assert manifest.read_bytes() == before


def test_migration_preflight_checks_the_real_es_mapping_before_offering_a_candidate(api, monkeypatch):
    from terminator.api import profile_migration, profiles_io

    client, root = api
    calls = _fake_es(monkeypatch)
    monkeypatch.setattr(profile_migration, "get_settings", profile_sources.get_settings)
    monkeypatch.setattr(profile_migration, "create_es_client", profile_sources.create_es_client)
    monkeypatch.setattr(profile_migration, "index_revision", lambda *_: ["synth", {"0": 2}, 3])
    planned = []
    monkeypatch.setattr(profile_migration.MigrationCandidates, "plan",
                        lambda self, *args, **kwargs: planned.append(args) or "a" * 32)

    def profile(name, missing=False):
        directory = root / name
        directory.mkdir()
        fields = {"id": "keyword", "amount": "float"}
        if missing:
            fields["old_flag"] = "keyword"
        profiles_io.write_profile(directory, {"data": {
            "adapter": "field_pool", "engine": "elasticsearch", "es_index": "permitted-source",
            "connected_read_only": True, "portable": True, "required_fields": list(fields),
            "field_types": fields, "identity_fields": ["id"],
        }, "metrics": {"metrics": [{"id": "total", "module": "aggregate", "dimensions": [],
                                    "measures": [{"key": "n", "op": "count"}]}]},
            "report": {"title": "虚构索引", "chapters": [{"id":"main", "number":1, "title":"章",
                "sections":[{"id":"sec","title":"节","renderer":"table_section","metrics":["total"]}]}]},
            "render": {}})
    profile("mapping_ok")
    profile("mapping_missing", True)

    response = client.post("/api/profile-migration/mapping_missing/check", json={})
    assert response.status_code == 200, response.text
    no = response.json()
    assert not no["canVerify"] and not no["token"] and not planned
    assert any(row["status"] == "blocked" and "字段「old_flag」缺失" in row["text"] for row in no["findings"])
    valid = client.post("/api/profile-migration/mapping_ok/check", json={}).json()
    assert valid["canVerify"] and len(planned) == 1, valid
    assert any(row["status"] == "ready" and "实际映射" in row["text"] for row in valid["findings"])
    assert set(p.name for p in root.iterdir()) == {"mapping_ok", "mapping_missing"}
    assert all(call == "connect" or call[:1] == ("mapping",) for call in calls)


def test_migration_reuses_authorization_before_revision_or_row_session(monkeypatch, tmp_path):
    from contextlib import ExitStack
    from fastapi import HTTPException
    from terminator.api import migration_candidate as mod

    class LocalClient:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
    monkeypatch.setattr(mod, "create_es_client", lambda settings: LocalClient())
    monkeypatch.setattr(mod, "index_revision", lambda *_: pytest.fail("must obtain a grant before revision"))
    monkeypatch.setattr(mod, "get_settings", lambda: Settings(_env_file=None))
    monkeypatch.setattr(mod, "engine_of", lambda _: "elasticsearch")  # Configuration admitted; the live grant still must be verified.

    def denied(*_):
        raise HTTPException(403, "raw service details not for display")
    monkeypatch.setattr(mod, "verify_saved_source", denied)
    data = {"engine":"elasticsearch", "connected_read_only":True, "es_index":"authorized-fixture"}
    for func in (
        lambda: mod.migration_revision(tmp_path, data, Settings(_env_file=None)),
        lambda: mod._client(stack, data),
    ):
        with ExitStack() as stack:
            with pytest.raises(ValueError, match="读取授权") as result:
                func()
            assert "raw service" not in str(result.value)
    monkeypatch.setattr(mod, "revision", lambda *_: ["old", {"0": 1}, 2])
    assert mod.migration_revision(tmp_path, {"engine":"elasticsearch"}, Settings(_env_file=None)) == ["old", {"0": 1}, 2]


def test_migration_accepts_only_bound_pure_date_utc_monthly_histogram():
    from terminator.api.profile_migration import monthly_date_field
    from terminator.config.schema import MetricDefinition

    profile = {"date_field": "day", "timezone": "UTC", "required_fields": ["day", "id"],
               "field_types": {"day": "date", "id": "keyword"}, "identity_fields": ["id"]}
    requested = {"field": "day", "calendar_interval": "month", "scope": "all"}

    def definition(**changes):
        return MetricDefinition(id="month_counts", module="date_histogram", params={**requested, **changes})

    assert monthly_date_field(definition(), profile) == "day"
    assert monthly_date_field(definition(calendar_interval="1M"), profile) == "day"
    bad = [
        (definition(calendar_interval="day"), profile, "月分桶"),
        (definition(query={"match_all": {}}), profile, "原生筛选"),
        (definition(offset="6h"), profile, "自定义"),
        (definition(), {**profile, "timezone": "+08:00"}, "UTC"),
        (definition(), {**profile, "target_month": "202601"}, "限制"),
        (definition(), {**profile, "row_filters": [{"field":"id","op":"eq","value":"QA"}]}, "行级"),
        (definition(), {**profile, "field_types": {"day": "datetime", "id": "keyword"}}, "纯日期"),
    ]
    for metric, data, message in bad:
        with pytest.raises(ValueError, match=message):
            monthly_date_field(metric, data)


def test_monthly_migration_checks_actual_mapping_without_changing_other_consumers():
    from types import SimpleNamespace
    from terminator.api.migration_rows import check_local_dates, validate_mapping

    current = {"type": "date"}
    client = SimpleNamespace(indices=SimpleNamespace(get_mapping=lambda **_: {
        "isolated-index": {"mappings": {"properties": {"day": current, "ticket": {"type": "keyword"}}}}
    }))
    schema = {"day": "date", "ticket": "keyword"}
    validate_mapping(client, "isolated-index", schema, exact_dates=("day",))
    for current in ({"type": "date", "format": "yyyy-MM-dd"}, {"type": "date", "ignore_malformed": True}):
        validate_mapping(client, "isolated-index", schema)
        with pytest.raises(ValueError, match="自定义"):
            validate_mapping(client, "isolated-index", schema, exact_dates=("day",))
    check_local_dates(SimpleNamespace(schema=schema), ("day",))
    with pytest.raises(ValueError, match="本地快照"):
        check_local_dates(SimpleNamespace(schema={"day":"datetime"}), ("day",))


@pytest.mark.parametrize("cancel", [False, True])
def test_migration_releases_row_iterator_before_client_on_failure_or_cancellation(monkeypatch, tmp_path, cancel):
    from contextlib import contextmanager, ExitStack
    from terminator.api import migration_candidate as mod

    trace = []
    item = mod.Candidate("a" * 32, tmp_path, "config-revision", ["data-revision"], "duckdb", "copy")
    @contextmanager
    def client():
        try:
            yield object()
        finally:
            trace.append("client closed")

    def read(*, guard, es, **kwargs):
        try:
            yield {"ticket": "QA"}
            if cancel:
                item.cancel.set()
                guard()
            yield {"ticket": "QA"}  # duplicate key fails out of the accumulator
        finally:
            trace.append("iterator closed")

    def context(stack, data):
        return {"es": stack.enter_context(client())}
    monkeypatch.setattr(mod, "_client", context)
    monkeypatch.setattr(mod, "read_rows", read)
    with pytest.raises(ValueError, match="迁移已取消" if cancel else "记录标识"):
        with ExitStack() as stack:
            mod._rows_proof(stack, tmp_path, {}, {"ticket":"keyword"}, ["ticket"], item)
    assert trace == ["iterator closed", "client closed"]
