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
