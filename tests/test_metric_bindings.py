from importlib import import_module

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.agent_core import TerminatorAgent
from terminator.analysis.metrics._query_plan import required_definitions
from terminator.analysis.portable import runtime
from terminator.analysis.result_store import ResultStore
from terminator.api import metric_check, preview_cache, profiles_io
from terminator.config.profile import metric_requirements_from_profile, read_profile
from terminator.config.settings import Settings
from terminator.data import dataset
from terminator.render.xlsx_ledger import render_ledger


def test_check_and_execution_share_all_consumers_and_upstream_inputs(tmp_path, monkeypatch):
    mids = ("body", "side", "summary", "overview", "global", "text", "ledger")
    items = [{"id": mid, "module": "count_total"} for mid in (*mids, "source", "spare")]
    items[3]["inputs"] = {"base": "source"}
    items[-2].update(module="terms_distribution", field="missing")
    cfg = {
        "data": {"es_index": "test"},
        "metrics": {"metrics": items},
        "report": {"metrics": ["global"], "chapters": [{"id": "a", "sections": [
            {"id": "s", "metrics": ["body"]}]}]},
        "narrative": {"metrics": ["text"]},
        "render": {"ledgers": {"book": {"metric": "ledger"}}, "content_templates": {
            "sections": {"s": {"blocks": [{"type": "row", "blocks": [
                {"type": "table", "province_column": {"metric": "side"}}
            ]}]}},
            "chapter_summaries": {"a": [{"metric": "summary"}]},
            "chapter_overviews": {"a": "{overview.total} {unknown.total}"},
        }},
    }
    required = metric_requirements_from_profile(cfg)
    assert required.ids == mids
    plan = required_definitions(required.ids, items)
    assert tuple(plan) == (*mids[:3], "source", *mids[3:])
    profiles_io.write_profile(tmp_path, cfg)
    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda *_: {"other": "keyword"})
    check = metric_check.check_profile(str(tmp_path))
    assert check["checked"]["referenced"] == len(plan)
    assert any(f["target"] == "missing" and f["severity"] == "blocking" for f in check["findings"])


def test_only_active_dependencies_identify_a_verified_calculation(tmp_path, monkeypatch):
    from terminator.analysis import result_store

    monkeypatch.setattr(result_store, "revision", lambda *_: ["test", {"0": 1}, 1])
    lookup = tmp_path / "lookup.csv"
    source = {"id": "base", "module": "count_total", "source_path": str(lookup)}
    derived = {"id": "view", "module": "result_projection", "inputs": {"source": "base"}}
    spare = {"id": "unused", "module": "aggregate"}
    items = [source, derived, spare]
    cfg = {"metrics": {"metrics": items}, "data": {}, "report": {"metrics": ["view"]}}
    store = ResultStore(tmp_path / "profiles" / "test", cfg, metric_requirements_from_profile(cfg), Settings())
    first = store.key()
    assert first and first.canvas
    items.reverse()
    spare["module"] = "count_total"
    assert store.key() == first
    lookup.write_text("a", encoding="utf-8")
    assert store.key().canvas != first.canvas
    lookup.unlink()
    source["field"] = "changed"
    assert store.key().canvas != first.canvas
    del source["field"]
    assert store.key() == first
    items.append(dict(spare))
    assert store.key() is None
    items.pop()
    source["inputs"] = {"source": "view"}
    with pytest.raises(ValueError, match="cycle"):
        required_definitions(("view",), items)
    assert store.key() is None
    source["inputs"] = {"source": "missing"}
    assert store.key() is None


def test_business_sample_binding_is_part_of_the_calculation_scope(tmp_path, monkeypatch):
    from terminator.analysis import result_store

    monkeypatch.setattr(result_store, "revision", lambda *_: ["dataset", "v1", 1])
    monkeypatch.setattr(result_store, "rule_revision", lambda *_: "confirmed")
    block = {"type": "table", "metric": "n", "business_sample_id": "first"}
    cfg = {
        "data": {"engine": "duckdb", "dataset_id": dataset.new_id()},
        "report": {"chapters": [{"id": "a", "sections": [{"id": "s", "metrics": ["n"]}]}]},
        "metrics": {"metrics": [{"id": "n", "module": "aggregate"}]},
        "render": {"content_templates": {"sections": {"s": {"blocks": [block]}}}},
    }
    store = ResultStore(tmp_path / "profiles" / "sample", cfg, metric_requirements_from_profile(cfg), Settings())
    key = store.key()
    assert key and key.canvas
    block["title"] = "新标题"
    assert store.key() == key
    block["business_sample_id"] = "second"
    assert store.key().canvas != key.canvas


def test_reorder_uses_memory_disk_and_formal_results_in_current_order(tmp_path, monkeypatch):
    api = import_module("terminator.api.app")
    target = tmp_path / "profiles" / "fact_order"
    target.mkdir(parents=True)
    monkeypatch.setattr(api, "PROFILES_DIR", target.parent)
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    data = {"engine": "duckdb", "adapter": "field_pool", "dataset_id": dataset.new_id(),
            "field_types": {"amount": "number"}, "required_fields": ["amount"]}

    def measure(mid, op):
        return {"id": mid, "module": "aggregate", "measures": [{"key": "value", "op": op, "field": "amount"}]}

    def sheet(mid):
        return {"metric": mid, "sheets": [{"sheet_name": mid, "rows": "items",
                "columns": [{"key": "value", "label": "金额"}]}]}

    items = [measure("money", "sum"), measure("mean", "avg"), measure("peak", "max"),
             measure("floor", "min"), measure("spare", "max")]
    chapters = [{"id": mid, "sections": [{"id": mid + "_section", "metrics": [mid]}]}
                for mid in ("peak", "floor")]
    ledgers = {mid: sheet(mid) for mid in ("money", "mean")}
    profiles_io.write_profile(target, {"data": data, "metrics": {"metrics": items},
                                      "report": {"chapters": chapters}, "render": {"ledgers": ledgers}})
    template = target / "render.yaml"
    template.write_text(template.read_text("utf8").replace("money:", "money:  # 原有金额规则"), "utf8")
    csv = tmp_path / "source.csv"
    csv.write_text("amount\n10\n20\n30\n", encoding="utf-8")
    dataset.import_local(target, data, csv, replace=False)
    client = TestClient(api.create_app())
    base = "/api/profiles/" + target.name

    def preview(**options):
        response = client.get("/api/reports/preview", params={"profile": target.name, **options})
        assert response.is_success, response.text
        assert not response.json()["mock"]
        return response.json()

    first = preview(refresh=True)
    assert first["overviewValues"]["money"]["total"] == "3"
    fetched_at = first["previewFetchedAt"]
    assert fetched_at and fetched_at.endswith("Z")
    chapters.reverse()
    assert client.put(base, json={"parts": {"report": {"chapters": chapters}}}).is_success
    assert client.put(base + "/ledgers", json={"ledgers": dict(reversed(list(ledgers.items()))), "replace": True}).is_success
    assert list(read_profile(str(target))["render"]["ledgers"]) == ["mean", "money"]
    assert "# 原有金额规则" in template.read_text("utf8")
    items[-1] = measure("spare", "min")
    assert client.put(base, json={"parts": {"metrics": {"metrics": items}}}).is_success
    with monkeypatch.context() as patch:
        patch.setattr(ResultStore, "load_stamped", lambda *_: pytest.fail("unexpected disk load"))
        current = preview(structure=True, reuse=True)
        assert [c["id"] for c in current["chapters"]] == ["floor", "peak"]
        assert current["previewReused"] and current["sourceRevision"] != first["sourceRevision"]
        assert current["previewFetchedAt"] == fetched_at

    preview_cache.clear(target)
    # Recreate the API and its memory cache; the surviving bytes are the stamped receipt.
    client = TestClient(api.create_app())
    restored = preview(structure=True, reuse=True)
    assert restored["previewReused"] and restored["previewFetchedAt"] == fetched_at
    assert preview(structure=True, reuse=False)["previewFetchedAt"] is None
    monkeypatch.setattr(runtime, "open_executor", lambda *_: pytest.fail("unexpected query"))
    report = TerminatorAgent().analyze(profile_path=str(target))
    assert tuple(report.metric_results) == ("floor", "peak", "mean", "money")
    out = tmp_path / "ledger.xlsx"
    render_ledger(report, read_profile(str(target))["render"], out)
    book = load_workbook(out, read_only=True)
    try:
        assert [(s.title, s["A2"].value) for s in book] == [("mean", 20), ("money", 60)]
    finally:
        book.close()
    items[0] = measure("money", "avg")
    assert client.put(base, json={"parts": {"metrics": {"metrics": items}}}).is_success
    changed = preview(structure=True, reuse=True)
    assert not changed["previewReused"] and changed["previewFetchedAt"] is None

    items[0] = measure("money", "sum")
    assert client.put(base, json={"parts": {"metrics": {"metrics": items}}}).is_success
    assert preview(structure=True, reuse=True)["previewReused"]
    csv.write_text("amount\n50\n", encoding="utf-8")
    dataset.import_local(target, data, csv, replace=False)
    changed = preview(structure=True, reuse=True)
    assert not changed["previewReused"] and changed["previewFetchedAt"] is None
