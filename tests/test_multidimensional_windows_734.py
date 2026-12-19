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

from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.contribution_windows import compare, configuration
from terminator.api.metric_plan import validate_metric_plan
from terminator.config.settings import get_settings
from terminator.data import dataset

APP = importlib.import_module("terminator.api.app")
KEYS = ["region", "grid", "category", "topic"]
FIELDS = {**dict.fromkeys(KEYS + ["phase", "status"], "keyword"), "amount": "integer"}
BRIDGE = {"id": "comparison", "module": "directional_contribution",
          "inputs": {"before": "early", "after": "later"}, "window_keys": KEYS,
          "window_count_key": "n", "window_period_field": "phase", "window_status_key": "status", "window_small_base": 5}


def aggregate(metric_id: str, phase: str) -> dict:
    return {"id": metric_id, "module": "aggregate", "dimensions": [{"key": k, "field": k} for k in [*KEYS, "status"]],
            "measures": [{"key": "n", "op": "sum", "field": "amount"}],
            "filters": [{"field": "phase", "op": "eq", "value": phase}]}


def fact(phase, region, category, topic, amount, status="reported"):
    return dict(phase=phase, region=region, grid="same-grid", category=category,
                topic=topic, status=status, amount=amount)


FACTS = [
    fact("first", "North", "traffic", "payment", 10), fact("second", "North", "traffic", "payment", 7),
    fact("first", "North", "traffic", "query", 2), fact("second", "North", "traffic", "query", 5),
    fact("first", "North", "permit", "query", 0), fact("second", "North", "permit", "query", 2),
    fact("first", "South", "traffic", "payment", 1),
    fact("first", "Other", "green", "query", 0), fact("second", "Other", "green", "query", None, "not_operating"),
]


def test_window_definition_preflight():
    before = aggregate("early", "first")
    after = aggregate("later", "second")
    plan = [before, after, BRIDGE]
    assert validate_metric_plan(plan)["ok"]
    wrong_shape = {**after, "dimensions": after["dimensions"][:-1]}
    assert not validate_metric_plan([before, wrong_shape, BRIDGE])["ok"]
    wrong_measure = {**after, "measures": [{"key": "n", "op": "avg", "field": "amount"}]}
    assert not validate_metric_plan([before, wrong_measure, BRIDGE])["ok"]
    changed_filter = {**after, "filters": [*after["filters"], {"field": "region", "op": "eq", "value": "North"}]}
    assert not validate_metric_plan([before, changed_filter, BRIDGE])["ok"]
    same_period = aggregate("later", "first")
    assert not validate_metric_plan([before, same_period, BRIDGE])["ok"]
    date_before = {**before, "filters": [], "period": {"field": "day", "start": "2026-01-01", "end": "2026-02-01"}}
    date_after = {**after, "filters": [], "period": {"field": "day", "start": "2026-02-01", "end": "2026-03-01"}}
    explicit_dates = {k: v for k, v in BRIDGE.items() if k != "window_period_field"}
    assert validate_metric_plan([date_before, date_after, explicit_dates])["ok"]
    overlap = {**date_after, "period": {**date_after["period"], "start": "2026-01-31"}}
    assert not validate_metric_plan([date_before, overlap, explicit_dates])["ok"]


def test_window_rejects_truncation_duplicate_grain_and_new_version():
    before = {**aggregate("early", "first"), "engine": "duckdb", "dataset": "current",
              "version": 1, "complete": True, "approximate": False, "groups": 1,
              "items": [dict(region="North", grid="1", category="a", topic="b", status="reported", n=1)]}
    after = {**before, "id": "later"}
    spec = configuration(BRIDGE, BRIDGE["inputs"])
    good = compare({"before": before, "after": after}, spec, 1)
    assert good["delta_total"] == 0 and good["complete"]
    lhs = {**before, "groups": 2, "items": [before["items"][0], {**before["items"][0], "topic": "c", "n": 4}]}
    rhs = {**after, "groups": 2, "items": [{**after["items"][0], "n": 3}, {**after["items"][0], "topic": "c", "n": 2}]}
    limited = compare({"before": lhs, "after": rhs}, spec, 1)
    assert len(limited["rows"]) == limited["rows_omitted"] == 1
    assert (limited["delta_total"], limited["increase"], limited["decrease"]) == (0, 2, 2)
    with pytest.raises(ValueError, match="截断"):
        compare({"before": before, "after": {**after, "groups": 2}}, spec, None)
    with pytest.raises(ValueError, match="多个"):
        compare({"before": before, "after": {**after, "groups": 2,
                                               "items": after["items"] * 2}}, spec, None)
    with pytest.raises(ValueError, match="数据版本"):
        compare({"before": before, "after": {**after, "version": 2}}, spec, None)
    with pytest.raises(ValueError, match="与非零"):
        conflict = {**after["items"][0], "status": "unverified"}
        compare({"before": before, "after": {**after, "items": [conflict]}}, spec, None)


def test_anomaly_candidates_use_both_thresholds_and_full_untrimmed_comparison():
    dims = [{"key": k, "field": k} for k in KEYS]
    config = {**BRIDGE, "window_anomaly_pct": 50, "window_anomaly_delta": 2}
    spec = configuration(config, config["inputs"])
    def row(region, count):
        return {**dict.fromkeys(KEYS, "fixed"), "region": region, "n": count, "status": "reported"}
    old = [row("A", 1000), row("B", 20), row("C", 10), row("D", 0), row("E", 1), row("F", 120)]
    new = [row("A", 1100), row("B", 10), row("C", 15), row("D", 75), row("E", 63)]
    def data(rows):
        return {"items": rows, "groups": len(rows), "complete": True, "approximate": False,
                "engine": "duckdb", "version": 1, "dimensions": [*dims, {"key": "status", "field": "status"}],
                "measures": [{"key": "n", "op": "count"}]}
    inputs = {"before": data(old), "after": data(new)}
    value = compare(inputs, spec, 1)
    assert value["rows"][0]["region"] == "A" and value["rows"][0]["anomaly_state"] == "below_threshold"
    assert [(r["region"], r["anomaly_state"]) for r in value["anomalyRows"]] == [("B", "fall")]
    assert (value["anomaly_count"], value["anomaly_evaluated"], value["anomaly_not_evaluated"],
            value["anomaly_rows_omitted"]) == (2, 3, 3, 1)
    complete = compare(inputs, spec, None)
    assert {r["region"]: r["anomaly_state"] for r in complete["rows"]} == {
        "A": "below_threshold", "B": "fall", "C": "rise", "D": "not_evaluated",
        "E": "not_evaluated", "F": "not_evaluated",
    }
    schema = describe("directional_contribution", config)
    assert set(schema["rowSets"]["anomalyRows"]) == complete["anomalyRows"][0].keys()
    assert set(schema["rowSets"]["summaryRows"]) == complete["summaryRows"][0].keys()
    assert "anomalyRows" not in compare(inputs, configuration(BRIDGE, BRIDGE["inputs"]), None)
    with pytest.raises(ValueError, match="同时"):
        configuration({**BRIDGE, "window_anomaly_pct": 50}, BRIDGE["inputs"])
    for illegal in (True, 0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="同时"):
            configuration({**config, "window_anomaly_pct": illegal}, BRIDGE["inputs"])


@pytest.mark.parametrize("engine", ["duckdb", "elasticsearch"])
def test_window_comparison_real_backend(engine, tmp_path: Path, monkeypatch):
    root = tmp_path / "profiles"
    profile = root / "window_demo"
    profile.mkdir(parents=True)
    metric_defs = [aggregate("early", "first"), aggregate("later", "second"),
                   {**BRIDGE, "window_anomaly_pct": 30, "window_anomaly_delta": 3}]
    data = {"engine": engine, "field_types": FIELDS, "required_fields": list(FIELDS)}
    with ExitStack() as stack:
        if engine == "duckdb":
            data.update(dataset_id=dataset.new_id(), adapter="field_pool")
            dataset.publish_rows(profile, data, FIELDS, lambda: (len(FACTS), iter(FACTS)), replace=False, expected=0)
        else:
            url = os.environ.get("DAT_TEST_ES_URL")
            if not url:
                pytest.skip("set DAT_TEST_ES_URL for the real Elasticsearch run")
            monkeypatch.setenv("ES_URL", url)
            get_settings.cache_clear()
            stack.callback(get_settings.cache_clear)
            es = stack.enter_context(Elasticsearch(url))
            index = "test-window-" + uuid4().hex
            es.indices.create(index=index, settings={"number_of_replicas": 0},
                              mappings={"properties": {k: {"type": kind} for k, kind in FIELDS.items()}})
            stack.callback(es.indices.delete, index=index)
            for doc in FACTS:
                es.index(index=index, document=doc)
            es.indices.refresh(index=index)
            data["es_index"] = index
        profile_parts = {
            "data": data, "metrics": {"metrics": metric_defs},
            "report": {"title": "window coverage", "chapters": [{"id": "root", "title": "root", "sections": [
                {"id": "report", "title": "report", "renderer": "table_section", "metrics": ["comparison"]},
            ]}]},
            "render": {"content_templates": {"sections": {"report": {"blocks": [
                {"type": "table", "metric": "comparison", "rows": "rows", "title": "windows",
                 "columns": [{"key": "delta", "label": "delta"}]},
            ]}}}},
        }
        for part, value in profile_parts.items():
            (profile / f"{part}.yaml").write_text(yaml.safe_dump(value), encoding="utf-8")
        monkeypatch.setattr(APP, "PROFILES_DIR", root)
        monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
        client = stack.enter_context(TestClient(APP.create_app()))
        response = client.get("/api/reports/preview", params={"profile": "window_demo", "refresh": True})
        assert response.is_success and response.json()["mock"] is False, response.text
        actual = response.json()["chapters"][0]["sections"][0]["blocks"][0]["data"]
        rows = {(r["region"], r["category"], r["topic"]): r for r in actual["rows"]}
        assert actual["status"] == "partial" and actual["complete"] is False
        assert actual["delta_total"] is None and actual["increase"] is None and actual["decrease"] is None
        assert actual["compared_delta_total"] == 2 and actual["compared_increase"] == 5
        assert actual["compared_decrease"] == 3 and actual["comparable_group_count"] == 3
        assert actual["summaryRows"][0]["incomparable_group_count"] == 2
        north = rows["North", "traffic", "payment"]
        assert north["delta"] == -3 and north["growth_pct"] == -30 and north["decrease_pct"] == 100
        assert north["anomaly_state"] == "fall"
        assert actual["anomaly_count"] == 1 and actual["anomalyRows"] == [north]
        small = rows["North", "traffic", "query"]
        assert small["delta"] == 3 and small["state"] == "small_base" and small["growth_pct"] is None
        assert small["anomaly_state"] == "not_evaluated"
        zero = rows["North", "permit", "query"]
        assert zero["before"] == 0 and zero["delta"] == 2 and zero["state"] == "zero_base"
        reported = rows["South", "traffic", "payment"]
        assert reported["before"] == 1 and reported["after"] is None and reported["delta"] is None
        unopened = rows["Other", "green", "query"]
        assert unopened["before"] == 0 and unopened["after"] is None and unopened["state"] == "not_operating"
