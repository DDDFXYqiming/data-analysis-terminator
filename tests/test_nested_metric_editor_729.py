import importlib
import json

import pytest
from fastapi.testclient import TestClient

from terminator.api.modules import module_schema
from terminator.api.nested_metric_edit import nested_params

APP = importlib.import_module("terminator.api.app")
FIELDS = {"province": "keyword", "theme": "keyword", "category": "keyword", "opened": "datetime",
          "amount": "integer", "content": "text"}
DATA = {"adapter": "excel", "es_index": "fixture", "field_types": FIELDS, "required_fields": list(FIELDS)}
OLD = {"id": "nested", "module": "terms_nested", "field": "province", "size": 10,
       "sub_agg": {"type": "terms", "field": "category", "size": 4, "exclude": ["未分类"], "old": "keep"},
       "sub_agg_name": "my_group", "sub2_agg": {"type": "date_histogram", "field": "opened", "format": "yyyy-MM"},
       "sub2_agg_name": "monthly_details", "base_filter": {"term": {"province": "北"}},
       "other_option": {"preserve": True}}


def test_edit_keeps_the_result_identity_and_untouched_legacy_options(tmp_path, monkeypatch):
    profile = tmp_path / "demo"
    profile.mkdir()
    metrics = profile / "metrics.json"
    for file, value in {"data": DATA, "metrics": {"metrics": [OLD]}, "report": {}}.items():
        (profile / f"{file}.json").write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setattr(APP, "PROFILES_DIR", tmp_path)
    client = TestClient(APP.app)
    url = "/api/profiles/demo/metrics"
    edit = {"id":"nested", "module":"terms_nested", "expected_metric": json.dumps(OLD)}
    original = metrics.read_bytes()
    for options in (
        {"params": {"sub_agg": json.dumps({"field":"content"})}},
        {"params": {"sub_agg": json.dumps({"type":"stats", "field":"amount"})}},
        {"params": {"sub_agg": json.dumps({"field":"theme","exclude":[]})}},
        {"params": {"sub_agg_name": "renamed"}},
        {"remove_params": ["sub_agg"]},
        {"params":{"base_filter":"unused"}},
        {"params":{"field":"content"}},
    ):
        assert client.post(url,json={**edit,**options}).status_code == 400
        assert metrics.read_bytes() == original
    result = client.post(url, json={**edit, "params": {
        "sub_agg": json.dumps({"field":"theme","size":3}),
        "sub2_agg": json.dumps({"calendar_interval":"week"}),
    }})
    assert result.status_code == 201, result.text
    saved = json.loads(metrics.read_text())["metrics"][0]
    assert saved == {**OLD, "sub_agg": {**OLD["sub_agg"],"field":"theme","size":3},
                     "sub2_agg": {**OLD["sub2_agg"],"calendar_interval":"week"}}
    assert client.post(url, json={**edit, "params":{"size":7}}).status_code == 409
    mutation = {**saved, "sub_agg": {"type": "filter", "filter": {"match_all": {}}}}
    assert client.post("/api/metrics/preview",json={"profile":"demo","metric":mutation}).status_code == 400


def test_safe_kinds_and_no_implicit_changes_to_existing_custom_children():
    saved = {**OLD, "sub2_agg": {"type":"filter","filter":{"term":{"province":"北"}}}}
    assert nested_params({"sub_agg":{"field":"theme"}}, saved, DATA, allowed_fields=FIELDS) == {
        "sub_agg": {**OLD["sub_agg"], "field":"theme"}
    }
    # An old saved rule can still be tried unchanged even if its field pool has not been declared.
    assert nested_params(saved, saved, {}, allowed_fields=[]) == saved
    assert nested_params({"sub2_agg":saved["sub2_agg"]}, saved, DATA, allowed_fields=FIELDS) == {
        "sub2_agg": saved["sub2_agg"]
    }
    with pytest.raises(ValueError, match="类型"):
        nested_params({"sub2_agg":{"type":"filter","field":"province"}}, saved, DATA, allowed_fields=FIELDS)
    for child in [
        {"type":"terms","field":"theme","size":0},
        {"type":"stats","field":"theme"},
        {"type":"date_histogram","field":"opened","calendar_interval":"arbitrary"},
        {"type":"percentiles","field":"amount","percents":[90,90]},
    ]:
        with pytest.raises(ValueError):
            nested_params({"sub_agg":child}, {}, DATA, allowed_fields=FIELDS)
    good = {"type":"percentiles","field":"amount","percents":[10,90]}
    assert nested_params({"sub_agg":good}, {}, DATA, allowed_fields=FIELDS) == {"sub_agg":good}
    assert next(p for p in module_schema("terms_nested")["params"] if p["key"]=="sub_agg")["formOmit"]
