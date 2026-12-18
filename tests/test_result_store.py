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
    cfg = {"data": data, "metrics": {"metrics": [{"id": "one", "source_path": str(lookup)}]}}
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
