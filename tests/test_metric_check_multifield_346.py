from __future__ import annotations

import pytest

from terminator.api import metric_check
from terminator.api.metric_check import _collect_mapping_paths, check_profile


def test_multifield_keyword_is_included():
    props = {"weekday_name": {"type": "text", "fields": {"keyword": {"type": "keyword"}}}}
    paths = _collect_mapping_paths(props)
    assert paths["weekday_name"] == "text"
    assert paths["weekday_name.keyword"] == "keyword"


def test_multiple_subfields_all_included():
    props = {"a": {"type": "text", "fields": {
        "keyword": {"type": "keyword"},
        "raw": {"type": "keyword"},
    }}}
    paths = _collect_mapping_paths(props)
    assert set(paths) == {"a", "a.keyword", "a.raw"}


def test_object_subfields_are_expanded():
    props = {"addr": {"properties": {"city": {"type": "keyword"}}}}
    paths = _collect_mapping_paths(props)
    assert paths["addr"] == ""
    assert paths["addr.city"] == "keyword"


def test_nested_type_descends():
    props = {"items": {"type": "nested", "properties": {"sku": {"type": "keyword"}}}}
    paths = _collect_mapping_paths(props)
    assert paths["items"] == "nested"
    assert paths["items.sku"] == "keyword"


def test_deeply_nested_object():
    props = {"a": {"properties": {"b": {"properties": {"c": {"type": "float"}}}}}}
    paths = _collect_mapping_paths(props)
    assert paths["a.b.c"] == "float"


def test_plain_fields_still_work():
    props = {"count": {"type": "integer"}, "name": {"type": "keyword"}}
    paths = _collect_mapping_paths(props)
    assert paths == {"count": "integer", "name": "keyword"}


def test_non_dict_spec_is_skipped_not_crashed():
    props = {"ok": {"type": "keyword"}, "bad": "not-a-dict"}
    paths = _collect_mapping_paths(props)
    assert paths == {"ok": "keyword"}


def test_missing_subfield_is_still_reported(monkeypatch):
    monkeypatch.setattr(
        metric_check,
        "_es_mapping_fields",
        lambda cfg, index: {"weekday_name": "text"},
    )
    report = check_profile("profiles/mock_library")
    hits = [f for f in report["findings"] if f["kind"] == "missing_field"]
    assert any("weekday_name.keyword" in f["target"] for f in hits), (
        "父字段存在不等于子字段存在"
    )


def test_multifield_no_longer_reported(monkeypatch):
    monkeypatch.setattr(
        metric_check,
        "_es_mapping_fields",
        lambda cfg, index: {
            "weekday_name": "text",
            "weekday_name.keyword": "keyword",
        },
    )
    report = check_profile("profiles/mock_library")
    hits = [f for f in report["findings"] if f["kind"] == "missing_field"]
    assert not [f for f in hits if "weekday_name" in f["target"]]


def test_text_without_keyword_is_not_aggregatable(monkeypatch):
    def fake(cfg, index):
        return {"book_category": "text"}

    monkeypatch.setattr(metric_check, "_es_mapping_fields", fake)
    report = check_profile("profiles/mock_library")
    kinds = {f["kind"] for f in report["findings"]}
    assert "not_aggregatable" in kinds
    hit = [f for f in report["findings"] if f["kind"] == "not_aggregatable"][0]
    assert "Fielddata" in hit["message"]


def test_text_with_keyword_is_not_flagged(monkeypatch):
    def fake(cfg, index):
        return {"loan_content": "text", "loan_content.keyword": "keyword"}

    monkeypatch.setattr(metric_check, "_es_mapping_fields", fake)
    report = check_profile("profiles/mock_library")
    assert not [f for f in report["findings"] if f["kind"] == "not_aggregatable"]


def test_keyword_field_is_fine(monkeypatch):
    monkeypatch.setattr(
        metric_check, "_es_mapping_fields",
        lambda cfg, index: {"loan_content": "keyword"},
    )
    report = check_profile("profiles/mock_library")
    assert not [f for f in report["findings"] if f["kind"] == "not_aggregatable"]


def test_mapping_unavailable_is_not_missing_field(monkeypatch):
    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda cfg, index: None)
    report = check_profile("profiles/mock_library")
    kinds = {f["kind"] for f in report["findings"]}
    assert "mapping_unavailable" in kinds
    assert "missing_field" not in kinds


def test_missing_field_is_not_not_aggregatable(monkeypatch):
    monkeypatch.setattr(
        metric_check, "_es_mapping_fields",
        lambda cfg, index: {"loan_content": "text", "loan_content.keyword": "keyword"},
    )
    report = check_profile("profiles/mock_library")
    assert not [f for f in report["findings"] if f["kind"] == "not_aggregatable"]
