from __future__ import annotations

import csv
import os
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.elapsed_duration_audit import Module
from terminator.config.schema import MetricDefinition
from terminator.data import dataset
from terminator.data.query_scope import query_context

OPTIONS = {
    "duration_topic_field": "topic",
    "duration_exclude_field": "marked",
    "duration_exclude_values": ["true"],
    "duration_evidence_field": "proof",
    "duration_evidence_limit": 1,
}
LEGACY = {
    "duration_start_field": "start", "duration_end_field": "end", "duration_region_field": "region",
    "duration_status_field": "kind", "duration_status_values": ["event"], "duration_timezone": "+08:00",
}
TYPES = {**dict.fromkeys(("proof", "region", "topic", "kind", "visibility"), "keyword"),
         "at": "date", "start": "datetime", "end": "datetime", "marked": "boolean"}
APRIL = "2026-04-01"
A = "2026-04-01T00:05:00+08:00"
B = "2026-03-31T16:00:00Z"


def fact(proof, *, region="North", topic="Equipment", start=A, end=B,
         marked=True, kind="event", visibility="public", at=APRIL):
    return dict(proof=proof, region=region, topic=topic, kind=kind, at=at,
                start=start, end=end, marked=marked, visibility=visibility)


FACTS = [
    fact("B-mask", marked=False), fact("A-mask"), fact("C-mask", end=A, marked=False),
    fact("D-mask", region="South", end=None, marked=None),
    fact("E-mask", kind="receipt"), fact("F-mask", topic=None, end=A, marked=False),
    fact("OUTSIDE_MONTH", at="2026-05-01"),
]
PRIVATE = fact("NOT_AUTHORIZED", visibility="private")


def normalize(rows, options, context=None):
    module = Module()
    definition = MetricDefinition(id="review", module=module.module, params={**LEGACY, **options})
    return module.normalize_pages(definition, [[{"_source": item} for item in chunk] for chunk in (rows[:1], rows[1:])],
                                  context or {})


def test_review_contract_paging_private_fields_and_compatibility():
    current = normalize(FACTS[:-1], OPTIONS)
    legacy = normalize(FACTS[:-1], {})
    assert legacy == {k: current[k] for k in legacy}
    assert not any(k.startswith("inversion_") for k in legacy)
    assert current == normalize(FACTS[-2::-1], OPTIONS)  # stable evidence even if hit order changes
    outputs = describe("elapsed_duration_audit", {**LEGACY, **OPTIONS})
    for name in ("inversion_rows", "inversion_evidence", "inversion_rule_rows"):
        assert all(set(row) == set(outputs["rowSets"][name]) for row in current[name])
        assert name not in describe("elapsed_duration_audit", LEGACY)["rowSets"]
    assert current["inversion_evidence"] == [
        dict(month="2026-04", region="North", topic="Equipment", evidence_key="A-mask",
             started_at="2026-03-31T16:05:00Z", ended_at=B, excluded=True)
    ]
    assert current["inversion_totals"]["evidence_omitted"] == 1
    no_proof = normalize(FACTS[:-1], {k: v for k, v in OPTIONS.items() if k != "duration_evidence_field"})
    assert not no_proof["inversion_evidence"] and no_proof["inversion_totals"]["evidence_omitted"] == 2
    unconfigured = normalize(FACTS[:-1], {"duration_topic_field": "topic"})["inversion_totals"]
    assert unconfigured["retained_observed"] == unconfigured["observed"] == 5 and unconfigured["excluded"] == 0
    missing = normalize([fact("G-mask", start="2026-04-01"), fact("H-mask", end="not-a-time")], OPTIONS)
    assert missing["inversion_totals"]["inversion_pct"] is None
    assert missing["inversion_totals"]["undetermined"] == 2


@pytest.mark.parametrize("invalid", [
    {"duration_topic_field": None}, {"duration_region_field": None}, {"duration_exclude_field": None},
    {"duration_exclude_values": []}, {"duration_exclude_values": [" "]},
    {"duration_evidence_limit": True}, {"duration_evidence_limit": 201},
])
def test_review_rejects_incomplete_parameters(invalid):
    with pytest.raises(ValueError, match="倒挂"):
        normalize(FACTS, {**OPTIONS, **invalid})


def assert_expected(result):
    rows = {(row["region"], row["topic"]): row for row in result["inversion_rows"]}
    north = rows["North", "Equipment"]
    assert (north["month"], north["observed"], north["parseable"], north["reversed"]) == ("2026-04", 3, 3, 2)
    assert (north["excluded"], north["retained_observed"], north["retained_parseable"], north["retained_reversed"]) == (1, 2, 2, 1)
    assert (north["inversion_pct"], north["retained_inversion_pct"]) == (66.67, 50)
    south = rows["South", "Equipment"]
    assert (south["marker_missing"], south["undetermined"], south["retained_undetermined"]) == (1, 1, 1)
    assert south["inversion_pct"] is None and south["retained_inversion_pct"] is None
    assert rows["North", None]["inversion_pct"] == 0
    assert result["inversion_totals"]["observed"] == 5
    assert result["inversion_evidence"][0]["evidence_key"] == "A-mask"
    assert result["inversion_evidence"][0]["started_at"] == "2026-03-31T16:05:00Z"
    assert result["inversion_totals"]["evidence_omitted"] == 1


def run_backend(data, *, es=None, profile=None):
    metric = {"id": "review", "module": "elapsed_duration_audit", **LEGACY, **OPTIONS}
    context = {**query_context(APRIL, "2026-04-30", data, ""), "data_profile": data, "profile_path": str(profile)}
    return execute_metrics(es, (metric["id"],), [metric], context)["review"]


def test_real_duckdb_scoped_review_uses_normalized_timestamps(tmp_path):
    profile = tmp_path / "sample"
    profile.mkdir()
    source = tmp_path / "fixture.csv"
    with source.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(TYPES))
        writer.writeheader()
        writer.writerows([*FACTS, PRIVATE])
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "adapter": "field_pool", "field_types": TYPES,
            "date_field": "at", "required_fields": list(TYPES), "timezone": "+08:00",
            "row_filters": [{"field": "visibility", "op": "eq", "value": "public"}]}
    dataset.import_local(profile, data, source, replace=True)
    assert_expected(run_backend(data, profile=profile))


def test_real_es_scoped_review(tmp_path):
    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for real Elasticsearch review")
    index = "dat-test-inversion-" + uuid4().hex
    mapped = {key: {"type": "date" if kind == "datetime" else kind} for key, kind in TYPES.items()}
    data = {"engine": "elasticsearch", "es_index": index, "date_field": "at", "field_types": TYPES,
            "timezone": "+08:00"}
    with Elasticsearch(url) as es:
        es.indices.create(index=index, settings={"number_of_replicas": 0}, mappings={"properties": mapped})
        try:
            bulk(es, [{"_index": index, "_source": row} for row in FACTS], refresh=True)
            assert_expected(run_backend(data, es=es, profile=tmp_path))
        finally:
            es.indices.delete(index=index)
