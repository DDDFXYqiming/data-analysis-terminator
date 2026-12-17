from __future__ import annotations

import glob
import os

import pytest

from terminator.api.group_field import group_fields, semantic_fields
from terminator.config.profile import read_profile


def _profile_names() -> list[str]:
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "profiles")
    return [os.path.basename(os.path.dirname(p)) for p in sorted(glob.glob(os.path.join(root, "*", "data.yaml")))]


def _data(name: str) -> dict:
    return read_profile(os.path.join("profiles", name))["data"]


def test_every_real_profile_has_dimensions() -> None:
    names = _profile_names()
    assert names, "没找到任何 profile"

    empty = []
    for name in names:
        data = _data(name)
        if not (data.get("field_types") or {}):
            continue
        if not semantic_fields(data):
            empty.append(name)

    assert not empty, f"这些档案算不出任何语义字段：{empty}"


def test_mock_library_sees_all_typed_columns() -> None:
    data = _data("mock_library")
    data["required_fields"] = ["book_category", "branch_name"]
    fields = semantic_fields(data)
    assert len(fields) == len(data["field_types"]), "字段数必须等于 field_types 的列数"

    measures = [f["name"] for f in fields if f["role"] == "measure"]
    assert set(measures) == {"satisf", "loan_hour", "loan_days", "amount"}


def test_dimension_measure_split_is_exclusive() -> None:
    for name in _profile_names():
        data = _data(name)
        types = data.get("field_types") or {}
        if not types:
            continue
        fields = semantic_fields(data)
        for f in fields:
            if f["type"] in ("number", "integer", "float"):
                assert f["role"] == "measure", f"{name}.{f['name']} 是数值列却不是度量"
            else:
                assert f["role"] == "dimension", f"{name}.{f['name']} 不是数值列却是度量"

        dims = {f["name"] for f in fields if f["role"] == "dimension"}
        meas = {f["name"] for f in fields if f["role"] == "measure"}
        assert not (dims & meas), f"{name} 有字段同时进了维度池和度量池"


def test_group_fields_returns_real_dimensions() -> None:
    data = _data("mock_library")
    got = group_fields(data)
    assert got, "mock_library 的 groupFields 不能是空的"
    assert "branch_name" in got, "分馆名是典型的分组字段"
    types = data.get("field_types") or {}
    numeric = {name for name, kind in types.items() if kind in ("number", "integer", "float")}
    assert {"amount", "loan_hour"} <= numeric
    assert numeric.isdisjoint(got)
    assert numeric <= {f["name"] for f in semantic_fields(data) if f["role"] == "measure"}


def test_placeholder_profile_does_not_crash() -> None:
    assert semantic_fields({"required_fields": ["a"]}) == []


def test_declared_calculate_role_wins() -> None:
    data = {
        "required_fields": ["a"],
        "field_types": {"a": "keyword"},
        "field_roles": {"a": "calculate"},
    }
    fields = semantic_fields(data)
    assert len(fields) == 1
    assert fields[0]["name"] == "a"
    assert fields[0]["type"] == "keyword"
    assert fields[0]["role"] == "measure"
    assert fields[0]["required"] is True


@pytest.mark.parametrize("name", ["mock_library", "mock_compat193", "mock_library"])
def test_api_payload_shape(name: str) -> None:
    data = _data(name)
    fields = semantic_fields(data)
    dims = [f["name"] for f in fields if f["role"] == "dimension"]
    meas = [f["name"] for f in fields if f["role"] == "measure"]
    assert len(dims) + len(meas) == len(fields)
    assert set(dims) | set(meas) == {f["name"] for f in fields}
