import os
import uuid
from pathlib import Path

import pytest
from elasticsearch import Elasticsearch

from terminator.analysis.metrics.execution import execute_metrics
from terminator.config.profile import load_profile
from terminator.data.importer import import_excel_to_es


def test_library_import_aggregates_all_weekdays():
    endpoint = os.getenv("TEST_ES_URL")
    if not endpoint:
        pytest.skip("需要独立测试集群 TEST_ES_URL")
    root = Path(__file__).resolve().parents[1] / "profiles"
    profile = load_profile(str(root / "mock_library"))
    path, = (root / "_mock_assets" / "mock_library").glob("*_202606.xlsx")
    index = "pytest_dat_" + uuid.uuid4().hex
    es = Elasticsearch(endpoint)
    try:
        stats = import_excel_to_es(es, index, path, profile=profile["data"])
        assert stats["success"] == 2400 and stats["failed"] == 0
        context = {"es": es, "es_index": index, "query": {"match_all": {}}}
        result = execute_metrics(es, ("lib_over24",), profile["metrics"]["metrics"], context, skip_llm=True)
        rows = result["lib_over24"]["weekday_rows"]
        assert [row["key"] for row in rows] == ["周" + day for day in "一二三四五六日"]
        assert sum(row["count"] for row in rows) == 2400
    finally:
        if es.indices.exists(index=index):
            es.indices.delete(index=index)
        es.close()


def test_only_requested_text_fields_receive_keyword_subfields():
    from terminator.data.importer import build_es_mapping

    fields = {"day": "text", "note": "text", "n": "integer"}
    mapping = build_es_mapping(fields, ["day"])["mappings"]["properties"]
    assert mapping["day"]["fields"]["keyword"]["type"] == "keyword"
    assert mapping["note"] == {"type": "text"}
    assert build_es_mapping(fields)["mappings"]["properties"]["day"] == {"type": "text"}
    for invalid in ("day", ["absent"], ["n"], [None]):
        with pytest.raises(ValueError, match="keyword_subfields"):
            build_es_mapping(fields, invalid)
