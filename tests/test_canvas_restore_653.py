from importlib import import_module

from fastapi.testclient import TestClient

from terminator.analysis import result_store
from terminator.api import preview_cache, profiles_io
from terminator.config.profile import load_metric_requirements, load_profile
from terminator.config.settings import get_settings


def test_opening_preview_restores_only_a_verified_complete_canvas(tmp_path, monkeypatch):
    api = import_module("terminator.api.app")
    target = tmp_path / "profiles" / "qa_canvas_restore_653"
    target.mkdir(parents=True)
    profiles_io.write_profile(target, {
        "data": {"adapter": "excel", "es_index": "fictional_orders", "portable": True},
        "metrics": {"metrics": [{"id": "orders", "module": "terms_distribution", "field": "store"}]},
        "report": {"chapters": [{"id": "c1", "title": "虚构台账", "number": 1, "sections": [
            {"id": "s1", "title": "分组", "renderer": "table_section", "metrics": ["orders"]},
        ]}]},
        "render": {"content_templates": {"sections": {"s1": {"blocks": [
            {"type": "table", "metric": "orders", "rows": "items"},
        ]}}}},
    })
    monkeypatch.setattr(api, "PROFILES_DIR", target.parent)
    version = ["fictional-index", {"0": 12}, 13]
    reads = []
    def data_revision(*args):
        reads.append(version)
        return version
    monkeypatch.setattr(result_store, "revision", data_revision)
    def not_compute(*args, **kwargs):
        raise AssertionError("opening a canvas must not run analysis")
    monkeypatch.setattr(api.modules, "analyze_profile", not_compute)
    cfg = load_profile(str(target))
    store = result_store.ResultStore(target, cfg, load_metric_requirements(str(target)), get_settings())
    results = {"orders": {"id": "orders", "items": [{"key": "虚构门店", "count": 13}]}}
    client = TestClient(api.create_app())
    def opening(*, reuse=True):
        response = client.get("/api/reports/preview", params={
            "profile": target.name, "structure": "true", "reuse": str(reuse).lower(),
        })
        assert response.is_success, response.text
        doc = response.json()
        data = doc["chapters"][0]["sections"][0]["blocks"][0]["data"]
        return doc["previewReused"], data
    try:
        assert opening() == (False, None)
        assert not reads  # No persisted candidate, no ES version lookup.
        key = store.key()
        store.save(key, results)
        reads.clear()
        assert opening(reuse=False) == (False, None) and not reads
        assert opening() == (True, results["orders"])

        switched = iter((version, ["fictional-index", {"0": 13}, 13]))
        monkeypatch.setattr(result_store, "revision", lambda *args: next(switched))
        race = client.get("/api/reports/preview", params={
            "profile": target.name, "structure": "true", "reuse": "true",
        })
        assert race.status_code == 409
        monkeypatch.setattr(result_store, "revision", data_revision)

        # A weak entry cannot masquerade as verified data if ES loses version access.
        version = None
        _, weak = api._preview_versions(target, cfg["data"], store.required)
        preview_cache.put(target, results, fingerprint=weak)
        assert opening() == (False, None)

        # A formal generation checkpoint in the same physical slot is not a canvas result.
        preview_cache.clear(target)
        version = ["fictional-index", {"0": 12}, 13]
        store.path.unlink()
        store.save_checkpoint(key, results)
        assert store.resume_count() == 1
        assert opening() == (False, None)

        # Out-of-band edits must not leave the canvas pinned to a process-lifetime
        # parsed profile even while other requests use the existing profile cache.
        store.save(key, results)
        assert opening() == (True, results["orders"])
        cfg_file = target / "metrics.json"
        previous = cfg_file.read_bytes()
        profiles_io.write_profile(target, {"metrics": {"metrics": [
            {"id": "orders", "module": "terms_distribution", "field": "store", "size": 1},
        ]}})
        assert opening() == (False, None)
        cfg_file.write_text("{invalid", encoding="utf-8")
        invalid = client.get("/api/reports/preview", params={
            "profile": target.name, "structure": "true", "reuse": "true",
        })
        assert invalid.status_code == 400 and "虚构门店" not in invalid.text
        cfg_file.write_bytes(previous)
        assert opening() == (True, results["orders"])

        # Legitimate source-less builds still get a complete same-release
        # canvas once they fetch it; their new receipt contains no v2 proof.
        monkeypatch.setattr(result_store, "receipt_scope", lambda *args: None)
        preview_cache.clear(target)
        assert opening() == (False, None)  # Cannot verify the old v2 producer.
        weak_scope = store.key()
        assert weak_scope and weak_scope.canvas is None
        store.save(weak_scope, results)
        assert opening() == (True, results["orders"])
        monkeypatch.setattr(result_store, "__version__", "next-ui-only")
        assert opening() == (False, None)
    finally:
        preview_cache.clear(target)
