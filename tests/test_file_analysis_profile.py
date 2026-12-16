import importlib

from fastapi.testclient import TestClient

from terminator.config.profile import read_profile


def test_file_wizard_assigns_an_independent_dataset_before_validation(tmp_path, monkeypatch):
    api = importlib.import_module("terminator.api.app")
    root = tmp_path / "profiles"
    root.mkdir()
    monkeypatch.setattr(api, "PROFILES_DIR", root)
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    client = TestClient(api.create_app())

    fields = [{"name": "store", "type": "string"}, {"name": "amount", "type": "number"}]
    options = {"fields": fields, "group_field": "store", "analysis": {"amount_field": "amount"}}
    for name, engine in (("shop_local", "duckdb"), ("shop_es", "elasticsearch")):
        created = client.post("/api/profiles", json={**options, "name": name, "engine": engine})
        assert created.status_code == 200, created.text
        data = read_profile(str(root / name))["data"]
        assert data["engine"] == engine
        if engine == "duckdb":
            assert "es_index" not in data and data["dataset_id"].startswith("ds_")
        else:
            assert "dataset_id" not in data and data["es_index"] == "shop_es_index"

    copy = client.post("/api/profiles", json={"from": "shop_local", "name": "shop_new"})
    assert copy.status_code == 200, copy.text
    ids = [read_profile(str(root / name))["data"]["dataset_id"] for name in ("shop_local", "shop_new")]
    assert ids[0] != ids[1]
    legacy = client.post("/api/profiles", json={"name": "shop_legacy", "fields": fields})
    assert legacy.status_code == 200, legacy.text
    legacy_data = read_profile(str(root / "shop_legacy"))["data"]
    assert "engine" not in legacy_data and legacy_data["es_index"] == "shop_legacy_index"


def test_local_preview_uses_only_published_rows_and_rejects_source_changes(tmp_path, monkeypatch):
    api = importlib.import_module("terminator.api.app")
    agent = importlib.import_module("terminator.agent_core")
    root = tmp_path / "profiles"
    root.mkdir()
    monkeypatch.setattr(api, "PROFILES_DIR", root)
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    forbidden = []

    def deny(*args, **kwargs):
        forbidden.append("Elasticsearch")
        raise AssertionError("local workflow must not connect to Elasticsearch")

    monkeypatch.setattr(agent, "create_es_client", deny)
    monkeypatch.setattr(api.modules, "es_reachable", deny)
    client = TestClient(api.create_app())
    request = {
        "name": "local_report", "engine": "duckdb",
        "fields": [{"name": "region", "type": "string", "alias": "区域"},
                   {"name": "sales", "type": "number", "alias": "金额"}],
        "analysis": {"amount_field": "sales"}, "group_field": "region",
    }
    assert client.post("/api/profiles", json=request).is_success
    base = "/api/profiles/local_report"
    endpoint = "/api/reports/preview"
    name = {"profile": request["name"]}
    profile = client.get(base).json()
    data = profile["parts"]["data"]
    assert "es_index" not in data and profile["dataset"]["version"] == 0
    assert client.get(endpoint, params=name).status_code == 400
    view = client.get(endpoint, params={**name, "structure": True}).json()
    assert not view["mock"] and view["chapters"][0]["sections"][0]["blocks"][0]["data"] is None
    assert client.post("/api/reports/run", json=name).status_code == 400
    for body in ({"parts": {"data": {**data, "dataset_id": "ds_" + "0" * 32}}},
                 {"data": {**data, "engine": "elasticsearch"}},
                 {"parts": [], "data": {**data, "row_filters": []}}):
        assert client.put(base, json=body).status_code == 400
    assert client.get(base).json()["parts"]["data"] == data

    def send(row):
        return client.post(base + "/import", files={"file": ("data.csv", ("区域,金额\n" + row).encode())})

    assert send("甲,10\n乙,0").json()["dataset"]["version"] == 1
    source = client.get(base + "/source-check?includeStats=true").json()
    assert source["matchedRows"] == 2 and source["engine"] == "duckdb"
    first = client.get(endpoint, params=name).json()
    assert not first["mock"]
    assert first["chapters"][0]["sections"][0]["blocks"][0]["data"]["items"][0]["amount"] == 10
    assert send("丙,wrong").status_code == 400
    assert client.get(endpoint, params=name).json()["sourceRevision"] == first["sourceRevision"]
    assert send("丙,30").json()["dataset"]["version"] == 2
    second = client.get(endpoint, params=name).json()
    assert second["sourceRevision"] != first["sourceRevision"]
    assert second["chapters"][0]["sections"][0]["blocks"][0]["data"]["items"][0]["amount"] == 40
    trial = "/api/metrics/preview"
    other = client.post(trial, json={**name, "metric": {"id": "x1", "module": "count_total"}})
    assert other.status_code == 400 and "Elasticsearch" in other.json()["detail"]
    stat = {"id": "unique_region", "module": "aggregate"}
    params = {"measures": [{"key": "n", "op": "distinct", "field": "region"}]}
    assert client.post(base + "/metrics", json={**stat, "analysis": params}).status_code == 201
    result = client.post(trial, json={**name, "metric": {**stat, **params}, "trialFor": "review"}).json()
    assert not result["mock"] and result["data"]["items"] == [{"n": 3}] and not result.get("trialId")
    assert not forbidden
