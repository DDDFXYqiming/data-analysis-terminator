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


def test_blank_profile_is_not_bound_to_deployment_es_default(api, monkeypatch):
    c,_ = api
    log = _fake_es(monkeypatch, configured=None)
    created = c.post("/api/profiles", json={"name":"unbound_local", "title":"空白草稿", "engine":"duckdb"})
    assert created.status_code == 200, created.text
    part = c.get("/api/profiles/unbound_local").json()["parts"]["data"]
    assert part["engine"] == "duckdb" and part["required_fields"] == []
    assert part.get("dataset_id") and not part.get("es_index")
    assert log == []
