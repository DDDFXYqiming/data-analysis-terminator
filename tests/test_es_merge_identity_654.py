"""Optional real ES regression; point DAT_TEST_ES654_URL at a disposable loopback node."""
from os import environ
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk

from terminator.data import es_import_merge as merger


@pytest.fixture
def target():
    url = environ.get("DAT_TEST_ES654_URL")
    if not url:
        pytest.skip("needs isolated real Elasticsearch")
    assert urlsplit(url).hostname in {"127.0.0.1", "::1", "localhost"}
    with Elasticsearch(url) as es:
        assert es.info()["cluster_name"].startswith("dat-es654-isolated-")
        index = "dat654_test_" + uuid4().hex
        es.indices.create(index=index, mappings={"properties": {
            "order_num": {"type": "keyword"}, "year": {"type": "integer"},
            "label": {"type": "keyword"}, "unselected": {"type": "keyword"},
        }})
        try:
            yield es, index
        finally:
            es.indices.delete(index=index)


def run(es, index, rows):
    return merger.merge(es, index, rows, ["order_num", "year"], len(rows), lambda: True, chunk_size=40)


def test_composite_paging_real_old_id_and_explicit_clear(target):
    es, index = target
    bulk(es, (
        {"_index": index, "_id": f"legacy-{year}",
         "_source": {"order_num": "O", "year": year, "label": "old", "unselected": "keep"}}
        for year in range(1027)
    ), refresh=True)
    row = {"order_num": "O", "year": 1026, "label": None}
    rows = [row, {"order_num": "NEW", "year": 5, "label": "added"}, row]
    assert run(es, index, rows) == {"added": 1, "updated": 1, "skipped": 1}
    assert run(es, index, rows) == {"added": 0, "updated": 0, "skipped": 3}
    assert es.count(index=index)["count"] == 1028
    assert es.get(index=index, id="legacy-1026")["_source"] == {**row, "unselected": "keep"}
    assert es.get(index=index, id="legacy-1025")["_source"]["label"] == "old"
    es.index(index=index, id="duplicate-legacy", document=row, refresh=True)
    with pytest.raises(ValueError, match="本批未写入"):
        run(es, index, [dict(row, label="must not land")])
    assert es.count(index=index)["count"] == 1029
    assert es.get(index=index, id="legacy-1026")["_source"]["label"] is None


def test_real_optimistic_conflict_is_not_reported_as_success(target, monkeypatch):
    es, index = target
    row = {"order_num": "O", "year": 2026, "label": "old"}
    es.index(index=index, id="legacy", document=row, refresh=True)
    real_bulk = merger.streaming_bulk

    def parallel_writer(es, actions, **kwargs):
        es.update(index=index, id="legacy", doc={"label": "concurrent"}, refresh=True)
        yield from real_bulk(es, actions, **kwargs)

    monkeypatch.setattr(merger, "streaming_bulk", parallel_writer)
    with pytest.raises(merger.MergeWriteError, match="已.*新增 0 条、更新 0 条"):
        run(es, index, [dict(row, label="should not overwrite")])
    assert es.count(index=index)["count"] == 1
    assert es.get(index=index, id="legacy")["_source"]["label"] == "concurrent"


def test_partial_update_keeps_derived_fields_and_new_rows_follow_original_rules(target):
    from decimal import Decimal

    from terminator.data.derived_fields import DerivedFields

    es, index = target
    derived = DerivedFields({"derived_fields": {
        "label": {"op": "lookup", "source": "status", "values": {"done": "closed"}, "default": "unknown"},
        "bucket": {"op": "lookup", "source": "label", "values": {"closed": "old"}},
        "duration": {"op": "elapsed_hours", "source": "start", "end": "end"},
    }})
    es.index(index=index, id="legacy", refresh=True, document={
        "order_num": "O", "year": 2026, "label": "closed", "bucket": "old", "duration": 9,
    })
    rows = [
        {"order_num": "O", "year": 2026, "start": "2026-09-01", "amount": Decimal("1.25")},
        {"order_num": "NEW", "year": 2026, "start": "2026-09-01"},
    ]
    assert merger.merge(es, index, rows, ["order_num", "year"], len(rows), lambda: True,
                        chunk_size=10, derived=derived) == {"added": 1, "updated": 1, "skipped": 0}
    updated = es.get(index=index, id="legacy")["_source"]
    assert updated["label"] == "closed" and updated["bucket"] == "old" and updated["duration"] == 9
    assert updated["amount"] == 1.25 and updated["start"] == "2026-09-01"
    added = es.search(index=index, query={"term": {"order_num": "NEW"}})["hits"]["hits"][0]["_source"]
    assert added["label"] == "unknown" and added["bucket"] is None and added["duration"] is None


@pytest.mark.parametrize("failure", ["open", "page", "timeout", None])
def test_pit_accepts_legacy_arguments_and_rejects_incomplete_reads(failure):
    from types import SimpleNamespace

    closed = []

    class Client:
        def open_point_in_time(self, *, index, keep_alive):
            assert index == "orders" and keep_alive
            if failure == "open":
                return {"id": "first", "_shards": {"failed": 1}}
            return {"id": "first"}

        def search(self, *, pit, allow_partial_search_results, **kwargs):
            assert failure != "open" and pit["id"] == "first"
            assert allow_partial_search_results is False
            return {"pit_id": "latest", "hits": {"hits": []}, "timed_out": failure == "timeout",
                    "_shards": {"failed": int(failure == "page")}}

        def close_point_in_time(self, *, id):
            closed.append(id)

    batches = iter([[('"A"',)], []])
    db = SimpleNamespace(execute=lambda _: SimpleNamespace(fetchmany=lambda count: next(batches)))
    if failure:
        with pytest.raises(ValueError, match="核对不完整"):
            merger._search(Client(), "orders", db, [("id",)], pytest.fail)
    else:
        merger._search(Client(), "orders", db, [("id",)], pytest.fail)
    assert closed == ["first" if failure == "open" else "latest"]
