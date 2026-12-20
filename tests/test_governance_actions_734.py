from __future__ import annotations

import importlib
import os
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from elasticsearch import Elasticsearch
from fastapi.testclient import TestClient

from terminator.analysis.metrics.standalone import governance_actions as governance
from terminator.analysis.metrics.result_contract import describe
from terminator.api.modules import get_output_fields, output_shape
from terminator.config.schema import MetricDefinition
from terminator.config.settings import get_settings
from terminator.data import dataset

APP = importlib.import_module("terminator.api.app")
PLAN = {
    "id": "actions", "module": "action_plan", "governance_record_field": "rid",
    "governance_repeat_fields": ["region", "grid", "written"], "governance_window_field": "period",
    "governance_receipt_action_field": "receipt_action", "governance_receipt_amount_field": "verified",
    "governance_actions": [
        {"key": "a", "field": "flag_a", "label": "Notify", "fraction": 0.5},
        {"key": "b", "field": "flag_b", "label": "Route", "fraction": 0.25},
        {"key": "c", "field": "flag_c", "label": "Triage", "fraction": 1},
    ],
}
SCHEMA = {**dict.fromkeys(["rid", "region", "grid", "written", "period", "receipt_action"], "keyword"),
          **dict.fromkeys(["flag_a", "flag_b", "flag_c"], "boolean"), "verified": "integer"}


def row(rid, window, words, membership, *, action=None, verified=None, region="North"):
    return dict(rid=rid, region=region, grid="grid", period=window, written=words,
                **{f"flag_{name}": name in membership for name in "abc"}, receipt_action=action, verified=verified)


FACTS = [
    row("r1", "one", "exact", "a"),
    row("r2", "one", "exact", "abc", action="a", verified=0),
    row("r3", "one", "exact", "bc"),
    row("r4", "two", "exact", "ac"),
    row("r5", "two", "exact", "b", region="South", action="b", verified=2),
    row("r6", "two", "unique", ""),
]


def test_config_contract_and_exact_measure_plan():
    params = {k: v for k, v in PLAN.items() if k not in {"id", "module"}}
    config = governance.configuration(params)
    query = governance.analysis(config)
    assert not query.dimensions
    assert max(len(m.keys or []) for m in query.measures) == 4
    assert all(m.op in {"count", "key_distinct", "extra_rows", "sum", "present"} for m in query.measures)
    with pytest.raises(ValueError, match="混用"):
        governance.configuration({**params, "rows": []})
    with pytest.raises(ValueError, match="比例"):
        governance.configuration({**params, "governance_actions": [{**params["governance_actions"][0], "fraction": 1.1}]})
    assert output_shape("action_plan") == output_shape("directional_contribution") == "dynamic"
    shape = describe("action_plan", PLAN)
    assert shape["rowSets"]["rows"]["actual_reduction"]["nullable"]
    assert shape["rowSets"]["rows"]["window_difference"]["nullable"]
    assert shape["rowSets"]["summaryRows"]["union_covered"]["type"] == "integer"
    window = describe("directional_contribution", {"window_keys": ["region", "topic"]})
    assert window["rowSets"]["rows"]["region"]["group"] and "compared_delta_total" in window["scalars"]


def test_rejects_ambiguous_or_truncated_source():
    config = governance.configuration(PLAN)
    bad = {"items": [{"unique_records": 1}], "total": 2, "approximate": False, "complete": True}
    with pytest.raises(ValueError, match="空行标识或重复"):
        governance.normalize(bad, config)
    with pytest.raises(ValueError, match="没有完整"):
        governance.normalize({**bad, "complete": False}, config)


@pytest.mark.parametrize(("engine", "variant"), [
    ("duckdb", "valid"), ("duckdb", "conflict"), ("duckdb", "missing_window"), ("elasticsearch", "valid"),
])
def test_governance_real_backends(engine, variant, tmp_path: Path, monkeypatch):
    facts = [dict(r) for r in FACTS]
    if variant == "conflict":
        facts[4]["receipt_action"] = "a"  # Actual receipt not assigned to an eligible action.
    if variant == "missing_window":
        facts[3]["period"] = None
    profile = tmp_path / "profiles" / "governance_demo"
    profile.mkdir(parents=True)
    data = {"engine": engine, "field_types": SCHEMA, "required_fields": list(SCHEMA)}
    with ExitStack() as stack:
        if engine == "duckdb":
            data.update(dataset_id=dataset.new_id(), adapter="field_pool")
            dataset.publish_rows(profile, data, SCHEMA, lambda: (len(facts), iter(facts)), replace=False, expected=0)
        else:
            url = os.environ.get("DAT_TEST_ES_URL")
            if not url:
                pytest.skip("set DAT_TEST_ES_URL to test real Elasticsearch")
            monkeypatch.setenv("ES_URL", url)
            get_settings.cache_clear()
            stack.callback(get_settings.cache_clear)
            es = stack.enter_context(Elasticsearch(url))
            index = "test-actions-" + uuid4().hex
            es.indices.create(index=index, settings={"number_of_replicas": 0},
                              mappings={"properties": {k: {"type": kind} for k, kind in SCHEMA.items()}})
            stack.callback(es.indices.delete, index=index)
            for doc in facts:
                es.index(index=index, document=doc)
            es.indices.refresh(index=index)
            data["es_index"] = index
        config = {
            "data": data, "metrics": {"metrics": [PLAN]},
            "report": {"title": "Action", "chapters": [{"id": "root", "title": "Root", "sections": [
                {"id": "report", "title": "Report", "renderer": "table_section", "metrics": ["actions"]},
            ]}]},
            "render": {"content_templates": {"sections": {"report": {"blocks": [
                {"type": "table", "metric": "actions", "rows": "rows", "title": "Actions",
                 "columns": [{"key": "covered", "label": "Covered"}]},
            ]}}}},
        }
        for name, body in config.items():
            (profile / f"{name}.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")
        monkeypatch.setattr(APP, "PROFILES_DIR", profile.parent)
        monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
        client = stack.enter_context(TestClient(APP.create_app()))
        response = client.get("/api/reports/preview", params={"profile": profile.name, "refresh": True})
        assert response.is_success and response.json()["mock"] is False, response.text
        results = response.json()["chapters"][0]["sections"][0]["blocks"][0]["data"]
        expected = describe("action_plan", PLAN)["rowSets"]
        assert all(set(row) == set(expected[name]) for name in expected for row in results[name])
        assert results["union_covered"] == 5 and results["overlap_rows"] == 3 and results["total"] == 6
        assert [r["covered"] for r in results["overlapRows"]] == [1, 2, 2]
        actions = {r["key"]: r for r in results["rows"]}
        assert [(r["covered"], r["exclusive"], r["shared"]) for r in results["rows"]] == [(3, 1, 2), (3, 1, 2), (3, 0, 3)]
        assert actions["a"]["whole_extra"] == 2 and actions["a"]["window_extra"] == 1
        assert actions["a"]["scenario_reduction"] == 0.5
        assert actions["b"]["whole_extra"] == 1  # Same grid and exact text in another region stays separate.
        assert actions["a"]["window_difference"] == (None if variant == "missing_window" else 1)
        assert actions["a"]["excluded_window_keys"] == (1 if variant == "missing_window" else 0)
        if variant == "conflict":
            assert "需核对" in results["receipt_state"] and results["actual_reduction"] is None
            assert all(r["actual_reduction"] is None for r in actions.values())
        else:
            assert results["receipt_count"] == 2 and results["actual_reduction"] == 2
            assert actions["a"]["actual_reduction"] == 0
            assert actions["c"]["actual_reduction"] is None


def test_history_contract_keeps_the_legacy_and_explicit_fields(tmp_path):
    from openpyxl import Workbook

    from terminator.analysis.metrics._registry import metric_module

    book = Workbook()
    book.active.append(["匹配短语", "区域"])
    book.active.append(["待复核", "北区"])
    book.save(tmp_path / "legacy.xlsx")
    module = metric_module("history_compare")
    old_spec = MetricDefinition("history", "history_compare", params={"source_path": "legacy.xlsx"})
    new_spec = MetricDefinition("history", "history_compare", params={"history_items": None})
    old = module.normalize(old_spec, {"hits": {"total": {"value": 0}}}, {"profile_path": str(tmp_path)})
    new = module.normalize(new_spec, {}, {"profile_path": str(tmp_path)})
    assert old["source_state"] == "legacy" and "data_gap" not in old
    assert new["source_state"] == "unconnected" and new["data_gap"]
    assert output_shape("history_compare") == "dynamic"
    assert (old.keys() | new.keys()) - {"id"} <= set(get_output_fields("history_compare"))


@pytest.mark.parametrize("missing", [False, True])
def test_first_priority_real_duckdb_keeps_intersections_and_no_inferred_receipt(tmp_path, monkeypatch, missing):
    facts = [dict(r) for r in FACTS]
    if missing:
        facts[0]["flag_a"] = None
    profile = tmp_path / "profiles" / "priority_demo"
    profile.mkdir(parents=True)
    plan = {**PLAN, "governance_assignment": "first"}
    plan.pop("governance_receipt_action_field")
    plan.pop("governance_receipt_amount_field")
    plan["governance_actions"] = [{**a, "priority": n} for a, n in zip(PLAN["governance_actions"], (2, 1, 3), strict=True)]
    data = {"engine": "duckdb", "field_types": SCHEMA, "required_fields": list(SCHEMA),
            "dataset_id": dataset.new_id(), "adapter": "field_pool"}
    dataset.publish_rows(profile, data, SCHEMA, lambda: (len(facts), iter(facts)), replace=False, expected=0)
    config = {
        "data": data, "metrics": {"metrics": [plan]},
        "report": {"title": "Priority", "chapters": [{"id": "root", "title": "Root", "sections": [
            {"id": "report", "title": "Report", "renderer": "table_section", "metrics": ["actions"]},
        ]}]},
        "render": {"content_templates": {"sections": {"report": {"blocks": [
            {"type": "table", "metric": "actions", "rows": "rows", "columns": [{"key": "assigned", "label": "Assigned"}]},
        ]}}}},
    }
    for name, body in config.items():
        (profile / f"{name}.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")
    monkeypatch.setattr(APP, "PROFILES_DIR", profile.parent)
    monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
    with TestClient(APP.create_app()) as client:
        res = client.get("/api/reports/preview", params={"profile": profile.name, "refresh": True})
    assert res.is_success, res.text
    results = res.json()["chapters"][0]["sections"][0]["blocks"][0]["data"]
    assert [r["key"] for r in results["rows"]] == ["b", "a", "c"]
    assert results["overlap_rows"] == 3
    assert all(r["actual_reduction"] is None for r in results["rows"])
    if missing:
        assert all((r["assigned"], r["scenario_reduction"], r["assignment_state"]) == (None, None, "missing_flags")
                   for r in results["rows"])
    else:
        assert [r["assigned"] for r in results["rows"]] == [3, 2, 0]
        assert [r["assigned_window_members"] for r in results["rows"]] == [2, 0, 0]
        assert [r["awaiting_evidence"] for r in results["rows"]] == [3, 2, 0]
        assert [r["covered"] for r in results["rows"]] == [3, 3, 3]
