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
    def first_block(preview):
        return preview["chapters"][0]["sections"][0]["blocks"][0]

    # The same true result can fill an updated presentation without recalculating.
    config = client.get(base).json()["parts"]
    config["report"]["title"] = "只改报表标题"
    assert client.put(base, json={"parts": {"report": config["report"]}}).is_success
    plain = client.get(endpoint, params={**name, "structure": True}).json()
    assert not plain["previewReused"] and first_block(plain)["data"] is None
    reuse = {**name, "structure": True, "reuse": True}
    reused = client.get(endpoint, params=reuse).json()
    assert reused["previewReused"] and not reused["mock"]
    assert reused["title"] == "只改报表标题" and reused["sourceRevision"] != first["sourceRevision"]
    assert first_block(reused)["data"]["items"][0]["amount"] == 10
    sample = client.get(endpoint, params={**reuse, "mock": True}).json()
    assert sample["mock"] and not sample["previewReused"]

    # A presentation save that changes chapter metrics changes the real analysis requirements.
    config["report"]["chapters"][0]["sections"][0]["metrics"] = []
    assert client.put(base, json={"parts": {"report": config["report"]}}).is_success
    changed = client.get(endpoint, params=reuse).json()
    assert not changed["previewReused"] and first_block(changed)["data"] is None
    config["report"]["chapters"][0]["sections"][0]["metrics"] = first["chapters"][0]["sections"][0]["metrics"]
    assert client.put(base, json={"parts": {"report": config["report"]}}).is_success
    first = client.get(endpoint, params=name).json()
    assert send("丙,wrong").status_code == 400
    assert client.get(endpoint, params=name).json()["sourceRevision"] == first["sourceRevision"]
    assert send("丙,30").json()["dataset"]["version"] == 2
    newer = client.get(endpoint, params=reuse).json()
    assert not newer["previewReused"] and first_block(newer)["data"] is None
    second = client.get(endpoint, params=name).json()
    assert second["sourceRevision"] != first["sourceRevision"]
    assert second["chapters"][0]["sections"][0]["blocks"][0]["data"]["items"][0]["amount"] == 40
    trial = "/api/metrics/preview"
    count = client.post(trial, json={**name, "metric": {"id": "x1", "module": "count_total"}})
    assert count.is_success and not count.json()["mock"] and count.json()["data"]["total"] == 3
    other = client.post(trial, json={**name, "metric": {"id": "x2", "module": "date_histogram_nested"}})
    assert other.status_code == 400 and "Elasticsearch" in other.json()["detail"]
    stat = {"id": "unique_region", "module": "aggregate"}
    params = {"measures": [{"key": "n", "op": "distinct", "field": "region"}]}
    assert client.post(base + "/metrics", json={**stat, "analysis": params}).status_code == 201
    result = client.post(trial, json={**name, "metric": {**stat, **params}, "trialFor": "review"}).json()
    assert not result["mock"] and result["data"]["items"] == [{"n": 3}] and not result.get("trialId")
    assert not forbidden


def test_legacy_es_layout_reuse_checks_import_revision(tmp_path, monkeypatch):
    api = importlib.import_module("terminator.api.app")
    root = tmp_path / "profiles"
    root.mkdir()
    monkeypatch.setattr(api, "PROFILES_DIR", root)
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    client = TestClient(api.create_app())
    name = "legacy_layout"
    request = {
        "name": name,
        "fields": [{"name": "store", "type": "string"}, {"name": "amount", "type": "number"}],
    }
    assert client.post("/api/profiles", json=request).is_success
    target = root / name
    assert not api.requires_real(api.load_profile(str(target)))
    computations = []

    from terminator.analysis import result_store
    from terminator.config.profile import load_metric_requirements

    version = ["fictional-index", {"0": 11}, 12]
    monkeypatch.setattr(result_store, "revision", lambda *args: version)

    def analyze(*args, **kwargs):
        computations.append(True)
        return {mid: {"total": 12} for mid in load_metric_requirements(str(target)).ids}

    monkeypatch.setattr(api.modules, "analyze_profile", analyze)
    monkeypatch.setattr(api.modules, "es_reachable", lambda cfg: True)
    endpoint = "/api/reports/preview"
    lookup = {"profile": name}
    first = client.get(endpoint, params=lookup).json()
    assert not first["mock"] and computations == [True]
    cfg = client.get("/api/profiles/" + name).json()["parts"]
    cfg["report"]["title"] = "变更展示名"
    assert client.put("/api/profiles/" + name, json={"parts": {"report": cfg["report"]}}).is_success
    view = {**lookup, "structure": True, "reuse": True}
    reused = client.get(endpoint, params=view).json()
    assert reused["previewReused"] and reused["title"] == "变更展示名"
    version = ["fictional-index", {"0": 12}, 13]
    api.preview_cache.mark_es_import(cfg["data"]["es_index"])
    after_import = client.get(endpoint, params=view).json()
    assert after_import["sourceRevision"] != reused["sourceRevision"] and not after_import["previewReused"]
    assert computations == [True]


def test_legacy_preview_keeps_verified_scope_fallback_without_using_it_as_a_result(tmp_path, monkeypatch):
    from terminator.analysis import result_store
    from terminator.config.profile import load_metric_requirements

    api = importlib.import_module("terminator.api.app")
    root = tmp_path / "profiles"
    root.mkdir()
    monkeypatch.setattr(api, "PROFILES_DIR", root)
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    client = TestClient(api.create_app())
    name = "legacy_fallback_preview"
    route = "/api/profiles/" + name
    assert client.post("/api/profiles", json={
        "name": name, "fields": [{"name": "store", "type": "string"}],
    }).is_success
    target = root / name
    assert not api.requires_real(api.load_profile(str(target)))
    revision = ["isolated-source", {"0": 11}, 12]
    monkeypatch.setattr(result_store, "revision", lambda *_: revision)
    monkeypatch.setattr(api.modules, "es_reachable", lambda _: True)
    calls = []

    def analyze(*_, **__):
        calls.append(True)
        if len(calls) > 1:
            raise RuntimeError("受控统计失败")
        return {mid: {"total": 12} for mid in load_metric_requirements(str(target)).ids}

    monkeypatch.setattr(api.modules, "analyze_profile", analyze)
    endpoint = "/api/reports/preview"

    def preview(**params):
        response = client.get(endpoint, params={"profile": name, **params})
        assert response.is_success, response.text
        return response.json()

    assert preview(refresh=True)["previewFetchedAt"]
    revision = ["isolated-source", {"0": 12}, 13]
    assert preview()["mock"] and len(calls) == 2
    # Merely opening an editable canvas must neither reveal the fallback as a
    # saved result nor consume the still-valid one-minute retry suppression.
    structure = preview(structure=True, reuse=True)
    assert not structure["previewReused"] and structure["previewFetchedAt"] is None
    again = preview()
    assert again["mock"] and again["previewFetchedAt"] is None
    assert "缓存下来的示例" in again["mock_reason"] and len(calls) == 2

    config = client.get(route).json()["parts"]["report"]
    config["title"] = "改变方案后需重新核对"
    assert client.put(route, json={"parts": {"report": config}}).is_success
    assert preview()["mock"] and len(calls) == 3
