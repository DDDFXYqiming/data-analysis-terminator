from __future__ import annotations

import os
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.expected_group_coverage import Module, Rules
from terminator.api.modules import module_schema
from terminator.config.schema import MetricDefinition
from terminator.data import dataset
from terminator.data.query_scope import query_context

PARAMS = {
    "coverage_keys": ["period", "region", "category"], "coverage_kind_field": "kind",
    "coverage_fact_value": "ticket", "coverage_receipt_value": "expected",
    "coverage_operating_field": "operation", "coverage_open_values": ["open"],
    "coverage_unopened_value": "closed", "coverage_reporting_field": "submission",
    "coverage_reported_value": "sent", "coverage_missing_value": "missing",
    "coverage_reported_count_field": "entry",
}
TYPES = {**dict.fromkeys(("kind", "period", "region", "category", "operation", "submission", "access"), "keyword"),
         "entry": "integer", "day": "date"}
METRIC = {"id": "coverage", "module": Module.module, **PARAMS}


def fact(region, *, category="One", access="public", period="2026-01"):
    return dict(kind="ticket", period=period, region=region, category=category, access=access, day=period + "-01")


def receipt(region, *, operation="open", submission="sent", entry=0, category="One", access="public", period="2026-01"):
    return {**fact(region, category=category, access=access, period=period), "kind": "expected",
            "operation": operation, "submission": submission, "entry": entry}


ROWS = [
    fact("A"), receipt("A", entry=1), receipt("A", category="Two"),  # no crossing between categories
    fact("B"), receipt("B", submission="missing", entry=None),
    receipt("C", operation="closed", submission=None, entry=None),
    receipt("D", operation=None, submission="sent"),
    fact("E"),
    receipt("F"), receipt("F"),  # duplicate zero evidence is inconclusive
    fact("G"), receipt("G", operation="closed", submission=None, entry=None),
    receipt("H", entry=2),  # a real declared positive can never silently become zero
    receipt(None),
    receipt("I", entry=None),
    receipt("J", operation="closed"),
    receipt("K", access="private"), fact("K", access="private"),
    receipt("L", period="2026-02"), fact("V", period="2026-02"),
]


def verify_first(result, version):
    rows = {(row["key2"], row["key3"]): row for row in result["rows"]}
    assert set(rows) == {
        (key, "One") for key in ("A", "B", "C", "D", "E", "F", "G", "H", None, "I", "J")
    } | {("A", "Two")}
    for key, expected in {
        ("A", "One"): ("recorded",1,1,1), ("A", "Two"): ("zero",0,0,0),
        ("B", "One"): ("missing_report",1,None,None), ("C", "One"): ("unopened",None,None,None),
        ("D", "One"): ("unknown",None,None,0), ("E", "One"): ("unlisted",1,None,None),
        ("F", "One"): ("conflict",None,None,None), ("G", "One"): ("conflict",1,None,None),
        ("H", "One"): ("conflict",None,None,2), (None, "One"): ("unkeyed",None,None,0),
        ("I", "One"): ("unknown",None,None,None), ("J", "One"): ("conflict",None,None,0),
    }.items():
        r = rows[key]
        assert (r["state"], r["observed_count"], r["confirmed_count"], r["declared_count"]) == expected
    contract = describe(Module.module)
    assert all(set(row) == set(contract["rowSets"]["rows"]) for row in rows.values())
    [summary] = result["summaryRows"]
    assert set(summary) == set(contract["rowSets"]["summaryRows"])
    assert summary == {
        "groups": 12, "confirmed_groups": 2, "recorded_groups": 1, "zero_groups": 1,
        "missing_report_groups": 1, "unopened_groups": 1, "unlisted_groups": 1, "unknown_groups": 2,
        "conflict_groups": 4, "unkeyed_groups": 1, "confirmed_subtotal": 1, "confirmed_total": None,
        "source_version": version,
    }


def run(data, profile, month="01", es=None):
    ctx = {**query_context(f"2026-{month}-01", f"2026-{month}-28", data, ""),
           "data_profile": data, "profile_path": str(profile)}
    return execute_metrics(es, (METRIC["id"],), [METRIC], ctx)["coverage"]


def test_actual_duckdb_respects_shared_authorization_and_distinguishes_coverage(tmp_path):
    profile = tmp_path / "coverage"
    profile.mkdir()
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": TYPES, "date_field": "day",
            "row_filters": [{"field": "access", "op": "eq", "value": "public"}]}
    dataset.publish_rows(profile, data, TYPES, lambda: (len(ROWS), iter(ROWS)), replace=True)
    verify_first(run(data, profile), 1)
    second = run(data, profile, "02")
    assert {(row["key2"], row["state"], row["confirmed_count"]) for row in second["rows"]} == {
        ("L", "zero", 0), ("V", "unlisted", None),
    }
    assert second["summaryRows"][0]["confirmed_subtotal"] == 0
    assert second["summaryRows"][0]["confirmed_total"] is None


def test_actual_es_respects_shared_authorization_and_distinguishes_coverage(tmp_path):
    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for the real Elasticsearch coverage check")
    index = "dat-test-expected-" + uuid4().hex
    data = {"engine": "elasticsearch", "es_index": index, "field_types": TYPES, "date_field": "day",
            "row_filters": [{"field": "access", "op": "eq", "value": "public"}]}
    with Elasticsearch(url) as es:
        es.indices.create(index=index, settings={"number_of_replicas": 0},
                          mappings={"properties": {key: {"type": kind} for key, kind in TYPES.items()}})
        try:
            bulk(es, [{"_index": index, "_source": row} for row in ROWS], refresh=True)
            verify_first(run(data, tmp_path, es=es), None)
        finally:
            es.indices.delete(index=index)


@pytest.mark.parametrize("overrides", [
    {"coverage_keys": []}, {"coverage_keys": ["region", "region"]},
    {"coverage_open_values": [None]}, {"coverage_reported_value": "missing"},
    {"coverage_open_values": ["closed"]}, {"coverage_receipt_value": "ticket"},
])
def test_refuses_ambiguous_configuration(overrides):
    with pytest.raises(ValueError):
        Rules.parse({**PARAMS, **overrides})


def test_exact_only_and_module_catalog_agree():
    module = Module()
    metric = MetricDefinition(id="coverage", module=module.module, params=PARAMS)
    with pytest.raises(ValueError, match="不补零"):
        module.normalize(metric, {"complete": False, "items": [], "groups": 3, "approximate": False}, {})
    schema = module_schema(module.module)
    assert schema["result_schema"] == describe(module.module)
    assert not schema["requires_llm"]
    assert schema["output_fields"] == ["rows", "summaryRows"]
