from __future__ import annotations

from pathlib import Path
from uuid import uuid4
import os

import pytest
from elasticsearch import Elasticsearch, helpers

from scripts.seed_es_similar_summary_sample import MAPPING, PROFILE, records
from terminator.analysis.metrics import execution
from terminator.analysis.metrics._llm_usage import metric_uses_llm
from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone import _record_scan
from terminator.config.profile import read_profile
from terminator.data.query_scope import query_context


def setup():
    config = read_profile(str(Path(__file__).resolve().parents[1] / "profiles" / PROFILE))
    return config["data"], config["metrics"]["metrics"]


def by_scope(result):
    return {(r["province"], r["theme"], r["month"]): r for r in result["similar_dimension_rows"]}


def fields(row):
    return tuple(row[k] for k in ("group_count", "involved_count", "leave_one_excess", "candidate_pairs"))


def run(es, metrics, data, scope=None):
    ctx = {**query_context(None, None, data, ""), "data_profile": data}
    if scope:
        ctx["query"] = scope
    return execution.execute_metrics(es, tuple(m["id"] for m in metrics), metrics, ctx)


def assert_results(result, metrics):
    full, month = (result[m["id"]] for m in metrics)
    northern = by_scope(full)["北", "设备", None]
    assert fields(northern) == (2, 5, 3, 3)
    assert fields(by_scope(full)["南", "设备", None]) == (0, 0, 0, 0)
    assert by_scope(full)["南", "设备", None]["max_similarity"] is None
    assert fields(by_scope(full)["北", "其他", None]) == (0, 0, 0, 0)
    assert fields(by_scope(month)["北", "设备", "2026-01"]) == (1, 2, 1, 1)
    assert by_scope(month)["北", "设备", "2026-01"]["max_similarity"] == .9
    assert fields(by_scope(month)["北", "设备", "2026-02"]) == (1, 2, 1, 1)
    assert northern["max_similarity"] > .96
    assert full["similar_review"]["display_omitted"] == 2 and len(full["similar_pair_samples"]) == 1
    assert full["similar_pair_samples"][0]["similarity"] == .9
    assert full["similar_pair_samples"][0]["similarity"] < northern["max_similarity"]
    assert full["similar_review"]["source_version"] is None
    assert full["similar_review"]["observed"] == 8
    assert full["exact_reducible"] == month["exact_reducible"] == 1
    assert full["province_overview_rows"][0]["province_excess_rows"] == 1
    assert full["province_overview_rows"][0]["province_duplicate_rows"] == 2
    assert all(k not in str(result) for k in ("SECRETAB", "PRIVATE_SYNTHETIC_", "synthetic-ticket-", "anchor_row", "candidate_row"))
    contract = describe("duplicate_groups", metrics[0])
    assert set(northern) == set(contract["rowSets"]["similar_dimension_rows"])
    assert not metric_uses_llm({**metrics[0], "reason_prompt": "do not call"})
    return full


@pytest.mark.parametrize("totals,pages,reason", [
    ({"value": 8, "relation": "gte"}, [8], "准确明细总数"),
    ({"value": 8, "relation": "eq"}, [3], "未读取全部分页"),
])
def test_es_incomplete_scan_cannot_become_full_summary(monkeypatch, totals, pages, reason):
    data, metrics = setup()

    def forced(*_args):
        for n in pages:
            yield {"hits": {"total": totals, "hits": [{"_source": row} for row in list(records())[:n]]}}

    monkeypatch.setattr(execution, "scroll_pages", forced)
    with pytest.raises(RuntimeError, match=reason):
        run(object(), metrics[:1], data)


def test_real_es_full_dimension_is_independent_of_evidence_cap(monkeypatch):
    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for an isolated Elasticsearch")
    data, metrics = setup()
    index = "dat-test-similar-" + uuid4().hex
    data = {**data, "es_index": index}
    # Exercise real Elasticsearch scroll pages including the final short page.
    monkeypatch.setattr(_record_scan, "_PAGE_SIZE", 3)
    with Elasticsearch(url) as es:
        es.indices.create(index=index, settings={"number_of_replicas": 0}, mappings={"properties": MAPPING})
        try:
            def add(items):
                helpers.bulk(es, ({"_index": index, "_source": row} for row in items), refresh=True)

            add(records())
            full = assert_results(run(es, metrics, data), metrics)
            capped = run(es, [{**metrics[0], "similar_bucket": 2}], data)[metrics[0]["id"]]
            assert capped["similar_review"]["status"] == "partial"
            assert capped["similar_dimension_rows"] == [] and capped["similar_group_count"] is None
            assert capped["similar_review"]["comparison_omitted"] == 1

            add(records(append=True))
            current = run(es, metrics, data)
            combined, monthly = (current[m["id"]] for m in metrics)
            assert fields(by_scope(combined)["北", "设备", None]) == (2, 6, 4, 4)
            assert fields(by_scope(combined)["南", "设备", None]) == (1, 2, 1, 1)
            assert fields(by_scope(monthly)["南", "设备", "2026-03"]) == (0, 0, 0, 0)
            assert len(combined["similar_pair_samples"]) == len(full["similar_pair_samples"]) == 1
            south = run(es, metrics, data, {"term": {"province": "南"}})
            assert set(k[0] for k in by_scope(south[metrics[0]["id"]])) == {"南"}
            assert not any("北" in str(row) for row in south[metrics[0]["id"]]["similar_pair_samples"])
            with pytest.raises(ValueError, match="行级限制"):
                run(es, metrics, {**data, "row_filters": [{"field": "province", "op": "eq", "value": "南"}]})
        finally:
            es.indices.delete(index=index)
