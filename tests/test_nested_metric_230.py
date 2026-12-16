import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from terminator.api.app import MetricCreateRequest, _append_metric
from terminator.config.profile import read_profile


def test_category_scope_and_round_trip(tmp_path):
    root = tmp_path / "example"
    source = Path(__file__).resolve().parents[1] / "profiles" / "mock_library"
    shutil.copytree(source, root)
    category = {"type": "terms", "field": "book_category"}

    def build(**args):
        return MetricCreateRequest(id="nested_test", module="date_histogram_nested",
                                   params={"field": "loan_date", "sub_agg": category, **args})

    before = (root / "metrics.yaml").read_bytes()
    for invalid in ({"size": False}, {"size": 1001}, {"size": 0}, {"type": "filter"}, {"unknown": 1}):
        with pytest.raises(ValidationError):
            build(sub_agg={**category, **invalid})
    for params in ({"field": category}, {"sub_agg": "{}"}, {"sub_agg": {**category, "field": "unknown_field"}}):
        with pytest.raises(ValueError):
            _append_metric(root, build(**params))
    assert (root / "metrics.yaml").read_bytes() == before
    _append_metric(root, build())
    assert read_profile(str(root))["metrics"]["metrics"][-1]["sub_agg"] == {**category, "size": 20}
