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
