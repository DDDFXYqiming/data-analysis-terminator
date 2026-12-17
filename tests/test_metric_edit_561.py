import json

import pytest

from terminator.api.metric_edit import MetricEditConflict, affected_ids, merge_metric_params, validate_metric_edit, verify_expected_metric


def test_patch_keeps_identity_and_unedited_configuration():
    original = {"id": "my_metric", "module": "terms_distribution", "size": 5, "historic_setting": "legacy"}
    assert verify_expected_metric(json.dumps(original), original, "my_metric", "terms_distribution") is original
    assert merge_metric_params(original, {"size": 3}, [], {"size"}) == {**original, "size": 3}
    assert merge_metric_params(original, {}, ["size"], {"size"}) == {k: v for k,v in original.items() if k != "size"}
    with pytest.raises(MetricEditConflict):
        verify_expected_metric(json.dumps(original), {**original, "size": 2}, "my_metric", "terms_distribution")
    with pytest.raises(MetricEditConflict):
        verify_expected_metric(json.dumps(original), original, "my_metric", "text_rules")
    with pytest.raises(ValueError):
        merge_metric_params(original, {"id": "other"}, [], {"id", "size"})


def test_nested_dependency_and_self_reference():
    metrics = [{"id": "aa", "module": "count_total"}, {"id": "bb", "module": "count_total", "inputs": {"source": "aa"}},
               {"id": "cc", "module": "count_total", "inputs": {"source": "bb"}}]
    assert affected_ids({m["id"]:m for m in metrics}, "aa") == {"aa", "bb", "cc"}
    with pytest.raises(ValueError, match="依赖成环"):
        validate_metric_edit(metrics, {**metrics[0], "inputs": {"source": "cc"}})
