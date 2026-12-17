from decimal import Decimal
import os
import uuid

import pytest

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.portable.definition import AnalysisSpec
from terminator.analysis.portable.query import bind, finish


FIELDS = {"region": "keyword", "channel": "keyword", "amount": "float"}
MEASURES = [
    {"key": "n", "op": "count"}, {"key": "amount", "op": "sum", "field": "amount", "precision": 3},
    {"key": "average", "op": "avg", "field": "amount"},
]


def spec():
    return {
        "dimensions": [{"key": "r", "field": "region"}, {"key": "c", "field": "channel"}],
        "measures": MEASURES,
        "sort": [{"key": "n", "order": "desc"}],
        "full_group_totals": True,
        "limit": 2,
    }


def test_display_limit_keeps_totals_and_does_not_sum_averages():
    s = AnalysisSpec.model_validate(spec())
    q = bind(s, {"data_profile": {"field_types": FIELDS}})
    rows = [
        {"r": "East", "c": "web", "n": 2, "amount": Decimal("30.001"), "average": Decimal("15.0005")},
        {"r": "East", "c": "shop", "n": 1, "amount": 5, "average": 5},
        {"r": "West", "c": None, "n": 1, "amount": 7, "average": 7},
    ]
    out = finish(q, "dimension_totals", rows, 4, "test")
    assert out["groupCoverage"] == {"all": 3, "listed": 2, "omitted": 1}
    assert out["fullMeasureTotals"] == {"n": 4, "amount": 42.001}
    assert out["items"][0]["r"] == "East" and out["items"][0]["c"] == "web"
    assert not out["complete"]
    assert len(finish(bind(s.model_copy(update={"limit": None}), {"data_profile": {"field_types": FIELDS}}),
                      "all", rows, 4, "test")["items"]) == 3
    assert any(r["c"] is None for r in rows)


def test_elasticsearch_enumerates_more_combinations_than_a_composite_page():
    url = os.getenv("TEST_ES_URL")
    if not url:
        pytest.skip("no disposable TEST_ES_URL")
    from elasticsearch import Elasticsearch
    from elasticsearch.helpers import bulk

    es = Elasticsearch(url)
    index = "test_dimension_totals_" + uuid.uuid4().hex
    try:
        es.indices.create(index=index, mappings={"properties": {
            "region": {"type": "keyword"}, "channel": {"type": "keyword"}, "amount": {"type": "double"},
        }})
        bulk(es, ({"_index": index, "_source": {"region": "same-region", "channel": f"shop{i:04d}", "amount": 1}}
                  for i in range(1003)), refresh=True)
        out = execute_metrics(es, ("m",), [{"id": "m", "module": "aggregate", **spec()}],
                              {"es_index": index, "data_profile": {"field_types": FIELDS, "engine": "elasticsearch"}})["m"]
        assert out["groupCoverage"] == {"all": 1003, "listed": 2, "omitted": 1001}
        assert out["fullMeasureTotals"] == {"n": 1003, "amount": 1003}
        assert len(out["items"]) == 2 and not out["complete"] and not out["approximate"]
    finally:
        if es.indices.exists(index=index):
            es.indices.delete(index=index)
        es.close()
