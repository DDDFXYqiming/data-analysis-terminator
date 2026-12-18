from types import SimpleNamespace

from terminator.analysis.result_store import ResultStore
from terminator.config.settings import Settings
from terminator.data import dataset


def test_restart_edit_dependency_change_pin_and_corrupt_receipt(tmp_path):
    root = tmp_path / "profiles" / "report"
    root.mkdir(parents=True)
    lookup = tmp_path / "lookup.csv"
    lookup.write_text("a", encoding="utf-8")
    types = {"name": "string"}
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": types}
    cfg = {"data": data, "metrics": {"metrics": [{"id": "one", "module": "aggregate", "source_path": str(lookup)}]}}
    def publish(value):
        dataset.publish_rows(root, data, types, lambda: (1, iter([{"name": value}])), replace=True)
    publish("a")
    before = dataset.current(root, data)
    def fresh():
        return ResultStore(root, cfg, SimpleNamespace(ids=("one",)), Settings())
    store = fresh()
    key = store.key()
    assert key
    results = {"one": {"count": 1, "rows": ["中文"]}}
    store.save(key, results)
    cfg["render"] = {"title": "new"}
    assert fresh().load(fresh().key()) == results
    lookup.write_text("b", encoding="utf-8")
    assert not fresh().load(fresh().key())
    lookup.write_text("a", encoding="utf-8")
    data["row_filters"] = [{"field": "name", "op": "eq", "value": "a"}]
    assert not fresh().load(fresh().key())
    del data["row_filters"]
    publish("b")
    assert not fresh().key(snapshot=before)
    assert not fresh().load(fresh().key())
    store.save(key, {"one": {"count": 999}})
    assert fresh().load(key) == results
    store.path.write_bytes(store.path.read_bytes()[:-1])
    assert not fresh().load(key)


def test_committed_rule_changes_invalidate_canvas_cache_and_analysis_uses_base_only(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from tests.test_business_rules_384 import CONTRACT, profile

    from terminator.agent_core import TerminatorAgent
    from terminator.analysis import result_store
    from terminator.api.business_rule_routes import business_rule_routes
    from terminator.config.profile import load_metric_requirements, read_profile

    target, _, _ = profile(tmp_path, "cached", declare=True)
    api = FastAPI()
    api.include_router(business_rule_routes(tmp_path / "profiles", tmp_path / "data"))
    client = TestClient(api)

    def do(mutation):
        base = "/api/business-rules/cached"
        proposal = client.post(base + "/preview", json={"contract": CONTRACT, "mutation": mutation})
        assert proposal.is_success, proposal.text
        result = client.post(base + "/confirm", json={"contract": CONTRACT, "token": proposal.json()["token"]})
        assert result.is_success, result.text
        return result.json()["version"]

    def use_threshold(threshold):
        return do({"action": "apply", "decision": {"scope": "profile", "threshold": threshold, "targets": ["cached"]}})

    use_threshold(30)
    agent = TerminatorAgent()
    cfg = read_profile(str(target))
    def store():
        return ResultStore(target, cfg, load_metric_requirements(str(target)), agent.settings)
    initial = store()
    key = initial.key()
    current = agent.analyze(profile_path=str(target), skip_llm=True).metric_results
    assert current["shops"]["businessRanking"]["threshold"] == 30
    current["shops"]["businessSubtables"] = {"canvas_only": True}
    initial.save(key, current)
    assert store().load(store().key()) == current
    clean = store().load_for_analysis(store().key())
    assert clean == {"shops": {k: val for k, val in current["shops"].items()
                               if k not in ("businessRanking", "businessSubtables")}}
    formal = agent.analyze(profile_path=str(target)).metric_results
    assert formal["shops"]["items"] == current["shops"]["items"]
    assert formal["shops"]["businessRanking"]["threshold"] == 30
    assert "businessSubtables" not in formal["shops"]

    version = use_threshold(14)
    assert store().key() != key and store().load(store().key()) is None
    changed = agent.analyze(profile_path=str(target), skip_llm=True).metric_results
    assert changed["shops"]["businessRanking"]["threshold"] == 14
    store().save(store().key(), changed)
    assert store().load(store().key()) == changed
    do({"action": "disable", "previous": version})
    assert store().load(store().key()) is None
    assert "businessRanking" not in agent.analyze(profile_path=str(target)).metric_results["shops"]

    def unavailable(_):
        raise OSError("cannot read rule metadata")
    monkeypatch.setattr(result_store, "rule_revision", unavailable)
    assert store().key() is None


def test_formal_checkpoint_reuses_only_complete_independent_statistics(tmp_path):
    target = tmp_path / "profiles" / "checkpoint"
    target.mkdir(parents=True)
    schema = {"store": "keyword"}
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": schema}
    definitions = [
        {"id": "basic", "module": "aggregate"},
        {"id": "model", "module": "root_causes"},
        {"id": "dependent", "module": "result_projection", "inputs": {"source": "model"}},
        {"id": "raw", "module": "sample_records"},
        {"id": "bad", "module": "aggregate"},
    ]
    cfg = {"data": data, "metrics": {"metrics": definitions}}
    required = SimpleNamespace(ids=tuple(x["id"] for x in definitions))
    dataset.publish_rows(target, data, schema, lambda: (1, iter([{"store": "只作虚构测试"}])), replace=True)
    def restart():
        return ResultStore(target, cfg, required, Settings())
    values = {
        "basic": {"count": 1}, "model": {"answer": "MODEL_OUTPUT_NOT_A_CHECKPOINT"},
        "dependent": {"value": "MODEL_DEPENDENT_NOT_A_CHECKPOINT"},
        "raw": {"rows": [{"text": "RAW_ROW_NOT_A_CHECKPOINT"}]},
        "bad": {"_error": "failed normalizer"},
    }
    before = restart()
    key = before.key()
    before.save_checkpoint(key, values)
    after = restart()
    assert key == after.key() and after.resume_count() == 1
    assert after.load(key) is None  # Never surface partial formal work on the canvas.
    assert after.load_for_analysis(key, allow_checkpoint=True) == {"basic": values["basic"]}
    assert b"NOT_A_CHECKPOINT" not in after.path.read_bytes()

    after.save(key, values)  # A full canvas entry supersedes the checkpoint.
    after.save_checkpoint(key, values)
    assert restart().load(key) == values
    data["target_month"] = "202611"
    assert restart().resume_count() == 0
    assert restart().load_for_analysis(restart().key(), allow_checkpoint=True) is None


def test_verified_canvas_survives_ui_release_without_minting_proof_for_legacy_or_raw_rows(tmp_path, monkeypatch):
    import hashlib
    import json

    from terminator.analysis import cache_contract, result_store

    target = tmp_path / "profiles" / "report"
    target.mkdir(parents=True)
    fields = {"store": "keyword"}
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": fields}
    dataset.publish_rows(target, data, fields, lambda: (1, iter([{"store": "虚构"}])), replace=True)
    definitions = [{"id": "one", "module": "count_total"}]
    cfg = {"data": data, "metrics": {"metrics": definitions}}
    results = {"one": {"total": 13, "businessRanking": {"canvas_only": True}}}
    store = ResultStore(target, cfg, SimpleNamespace(ids=("one",)), Settings())
    assert cache_contract.implementation_stamp()
    first = store.key()
    assert first and first.canvas
    # One old-format receipt (legacy version, checksum, full result) is still
    # readable on its own version, never by claiming it was generated by v2.
    legacy = json.dumps(results).encode()
    store.path.parent.mkdir(parents=True)
    legacy_blob = first.legacy.encode() + b"\n" + hashlib.sha256(legacy).hexdigest().encode() + b"\n" + legacy
    store.path.write_bytes(legacy_blob)
    assert store.load(first) == results
    assert store.path.read_bytes() == legacy_blob
    monkeypatch.setattr(result_store, "__version__", "next-ui-only")
    upgrade = store.key()
    assert upgrade.legacy != first.legacy and upgrade.canvas == first.canvas
    assert store.load(upgrade) is None
    assert store.path.read_bytes() == legacy_blob

    # Once generated with proof, a new app version can open the same aggregate;
    # formal generation still sees the filtered data and cannot displace it.
    store.save(upgrade, results)
    full = store.path.read_bytes()
    assert store.load(upgrade) == results
    monkeypatch.setattr(result_store, "__version__", "next-ui-only-again")
    next_ui = store.key()
    assert next_ui.canvas == upgrade.canvas
    assert store.load(next_ui) == results
    assert store.load_for_analysis(next_ui, allow_checkpoint=True) == {"one": {"total": 13}}
    store.save_checkpoint(next_ui, results)
    assert store.path.read_bytes() == full

    # An implementation change without a release bump invalidates a v2 receipt.
    monkeypatch.setattr(cache_contract, "implementation_stamp", lambda: "new-stats-code")
    incompatible = store.key()
    assert incompatible.legacy == next_ui.legacy and incompatible.canvas != next_ui.canvas
    assert store.load(incompatible) is None
    assert store.load_for_analysis(incompatible, allow_checkpoint=True) is None

    definitions[0]["module"] = "sample_records"
    raw = store.key()
    assert raw and raw.canvas
    store.save(raw, {"one": {"rows": [{"store": "合成原始行"}]}})
    monkeypatch.setattr(result_store, "__version__", "new-ui-only-with-samples")
    assert store.key().canvas != raw.canvas
    assert store.load(store.key()) is None


def test_unverified_custom_module_keeps_only_same_release_canvas_receipt(tmp_path, monkeypatch):
    from terminator.analysis import result_store
    from terminator.analysis.metrics import _registry

    target = tmp_path / "profiles" / "report"
    target.mkdir(parents=True)
    fields = {"store": "keyword"}
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": fields}
    dataset.publish_rows(target, data, fields, lambda: (1, iter([{"store": "虚构"}])), replace=True)
    cfg = {"data": data, "metrics": {"metrics": [{"id": "one", "module": "custom"}]}}

    class Custom:
        pass

    monkeypatch.setattr(_registry, "get_metric_modules", lambda: {"custom": Custom()})
    store = ResultStore(target, cfg, SimpleNamespace(ids=("one",)), Settings())
    key = store.key()
    assert key and key.legacy and key.canvas is None
    results = {"one": {"total": 13}}
    store.save(key, results)
    assert store.path.read_bytes().split(b"\n", 1)[0] == key.legacy.encode()
    assert store.load(store.key()) == results
    monkeypatch.setattr(result_store, "__version__", "next-ui-only")
    assert store.load(store.key()) is None
