from __future__ import annotations

import os
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch, helpers

from terminator.analysis.metrics import execution, result_contract
from terminator.analysis.metrics.standalone import _record_scan, duration_distribution as dist
from terminator.analysis.metrics.standalone.elapsed_duration_audit import Module
from tests.test_es_duration_quality_794 import DATA, FIXTURE, METRIC, compute, defn

ROWS = "duration_distribution_rows"
SUMMARY = "duration_distribution_summary_rows"
BASE = [1, 1, 0, 1, 1, 4]


def local(rows, metric=METRIC):
    return Module().normalize_pages(defn(metric), [[{"_source": row} for row in rows]], {"data_profile": DATA})


def verify(data, added=False):
    rows, [totals] = data[ROWS], data[SUMMARY]
    assert [r["kind"] for r in rows] == ["zero", "interval", "interval", "interval", "overflow", "invalid"]
    assert [r["count"] for r in rows] == ([2, 1, 0, 1, 2, 4] if added else BASE)
    assert [r["overdue"] for r in rows] == [0, 0, 0, 0, 2 if added else 1, None]
    assert [(r["lower_exclusive"], r["upper_inclusive"]) for r in rows] == [
        (None, 0), (0, 6), (6, 12), (12, 24), (24, None), (None, None),
    ]
    assert rows[2]["all_pct"] == rows[2]["valid_pct"] == 0
    assert rows[-1]["valid_pct"] is None
    assert sum(r["all_pct"] for r in rows) == pytest.approx(100)
    assert sum(r["valid_pct"] for r in rows[:-1]) == pytest.approx(100)
    assert [totals[k] for k in ("total", "valid", "zero", "overdue", "invalid")] == (
        [10, 6, 2, 2, 4] if added else [8, 4, 1, 1, 4]
    )
    assert [totals[k] for k in ("status_excluded", "missing_time", "invalid_time", "reversed")] == [1, 0, 2, 1]
    assert totals["total"] == sum(r["count"] for r in rows)
    assert totals["valid"] == sum(r["count"] for r in rows[:-1])
    assert totals["valid"] == data["quality_summary_rows"][0]["valid_duration"]
    assert totals["overdue"] == data["quality_summary_rows"][0]["overdue"]
    contract = result_contract.describe(METRIC["module"], METRIC)["rowSets"]
    assert set(rows[0]) == set(contract[ROWS])
    assert set(totals) == set(contract[SUMMARY])


def test_exact_boundaries_equivalent_units_and_legacy_shape():
    fixture = list(FIXTURE["rows"]())
    initial = local(fixture)
    verify(initial)
    converted = local(fixture, {**METRIC, dist.UNIT: "minutes", dist.EDGES: ["360", "720", "1440"]})
    assert converted[SUMMARY] == initial[SUMMARY]
    assert [r["count"] for r in converted[ROWS]] == BASE
    edited = local(fixture, {**METRIC, dist.UNIT: "minutes", dist.EDGES: ["360", "720", "1500"]})
    assert [r["count"] for r in edited[ROWS]] == [1, 1, 0, 2, 0, 4]
    assert [r["overdue"] for r in edited[ROWS]] == [0, 0, 0, 1, 0, None]
    assert edited[SUMMARY] == initial[SUMMARY]
    legacy = {k: v for k, v in METRIC.items() if k not in (dist.EDGES, dist.UNIT)}
    assert local(fixture, legacy) == {k: v for k, v in initial.items() if k not in (ROWS, SUMMARY)}


def test_empty_no_valid_and_exclusive_reasons():
    base = list(FIXTURE["rows"]())
    no_valid = local([*base[3:7], {**base[0], "opened": ""},
                      {**base[0], "status": "open", "opened": "bad", "closed": ""}])
    [summary] = no_valid[SUMMARY]
    assert summary["status"] == "no_valid"
    assert [summary[k] for k in ("total", "valid", "zero", "overdue", "invalid")] == [6, 0, None, None, 6]
    assert [summary[k] for k in ("status_excluded", "missing_time", "invalid_time", "reversed")] == [2, 1, 2, 1]
    assert all(r["count"] == r["all_pct"] == 0 and r["valid_pct"] is None for r in no_valid[ROWS][:-1])
    assert no_valid[ROWS][-1]["count"] == 6 and no_valid[ROWS][-1]["all_pct"] == 100
    empty = local([])
    assert empty[SUMMARY][0]["status"] == "empty"
    assert all(r["count"] == 0 and r["all_pct"] is r["valid_pct"] is None for r in empty[ROWS])


@pytest.mark.parametrize("changes", [
    {dist.EDGES: ["0"]}, {dist.EDGES: ["2", "1"]}, {dist.EDGES: ["1", "1.0"]},
    {dist.EDGES: ["1e-99999999"]}, {dist.EDGES: ["1e99999999"]}, {dist.EDGES: [True]},
    {dist.EDGES: ["0.0000000003"]}, {dist.EDGES: ["NaN"]}, {dist.EDGES: ["876001"]},
    {dist.EDGES: list(range(1, 22))}, {dist.EDGES: None}, {dist.UNIT: "days"}, {"scope": "all"},
])
def test_rejects_ambiguous_or_unauthorized_edges(changes):
    metric = {k: v for k, v in METRIC.items() if not k.startswith("duration_quality_")}
    with pytest.raises(ValueError, match="时长分箱"):
        Module().build_query(defn({**metric, **changes}), {"data_profile": DATA})


@pytest.mark.parametrize("relation", ["gte", "eq"])
def test_distribution_alone_refuses_incomplete_es(monkeypatch, relation):
    metric = {k: v for k, v in METRIC.items() if not k.startswith("duration_quality_")}
    def short(*args):
        yield {"hits": {"total": {"value": 8, "relation": relation},
                        "hits": [{"_source": next(FIXTURE["rows"]())}]}}
    monkeypatch.setattr(execution, "scroll_pages", short)
    with pytest.raises(RuntimeError, match="准确明细总数|未读取全部分页"):
        compute(object(), metric=metric)


def test_real_es_bins_on_three_four_scroll_pages(monkeypatch):
    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for isolated Elasticsearch")
    index = "dat-test-duration-bins-" + uuid4().hex
    data = {**DATA, "es_index": index}
    monkeypatch.setattr(_record_scan, "_PAGE_SIZE", 3)
    with Elasticsearch(url) as es:
        es.indices.create(index=index, settings={"number_of_replicas": 0}, mappings={"properties": FIXTURE["MAPPING"]})

        def add(append=False):
            helpers.bulk(es, ({"_index": index, "_id": r["rid"], "_source": r, "_op_type": "create"}
                              for r in FIXTURE["rows"](append=append)), refresh=True)
        try:
            add()
            verify(compute(es, data))
            assert compute(es, data, start="2026-03-01", end="2026-03-31")[SUMMARY][0]["status"] == "empty"
            add(append=True)
            verify(compute(es, data), added=True)
        finally:
            es.indices.delete(index=index)
