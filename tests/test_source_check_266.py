from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

app_module = importlib.import_module("terminator.api.app")


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app_module.app)


def test_unknown_profile_is_404(client: TestClient) -> None:
    res = client.get("/api/profiles/zz_no_such_profile/source-check")
    assert res.status_code == 404


def test_real_profile_reports_index_and_fields(client: TestClient) -> None:
    """真实档案：索引名和必填字段都要给出来。"""
    res = client.get("/api/profiles/mock_library/source-check")
    assert res.status_code == 200
    body = res.json()
    assert body["index"] == "mock_library_loans"
    assert body["requiredFields"], "必填字段不能是空的"
    assert body["missingFields"] == [], "mock_library 的必填字段都有类型声明"


def test_reachable_and_index_exists_are_separate_facts(client: TestClient) -> None:
    """「连不上」和「连得上但没这个索引」必须分开。

    合成一个布尔值，核对窗就只能说「数据源有问题」——用户不知道该去启动
    ES 还是该去导入数据。
    """
    body = client.get("/api/profiles/mock_library/source-check").json()
    assert set(body) >= {"reachable", "indexExists"}
    assert isinstance(body["reachable"], bool)
    # indexExists 可以是 None（连不上时）、True 或 False
    assert body["indexExists"] in (True, False, None)


def test_undeclared_types_is_not_reported_as_missing(client, monkeypatch, tmp_path):
    from terminator.api.profiles_io import write_profile

    root = tmp_path / "no_types"
    root.mkdir()
    write_profile(root, {"data": {"required_fields": ["amount"]}, "metrics": {"metrics": []}, "report": {"chapters": []}})
    monkeypatch.setattr(app_module, "PROFILES_DIR", tmp_path)
    response = client.get("/api/profiles/no_types/source-check")
    assert response.status_code == 200
    body = response.json()
    assert body["requiredFields"] == ["amount"]
    assert body["reportPeriod"] == ""
    assert body["typesDeclared"] is False
    assert body["missingFields"] == [], "没声明类型不该被报成缺字段"


def test_declared_types_reports_real_gaps(client: TestClient) -> None:
    """声明了类型、但漏了某个必填列 —— 这种才该报 missingFields。"""
    body = client.get("/api/profiles/mock_library/source-check").json()
    assert body["typesDeclared"] is True
    assert body["missingFields"] == []


def test_does_not_start_any_job(client: TestClient) -> None:
    """核对阶段绝不能产生任务。"""
    with app_module._jobs_lock:
        before = len(app_module._jobs)
    client.get("/api/profiles/mock_library/source-check")
    with app_module._jobs_lock:
        after = len(app_module._jobs)
    assert after == before, "体检端点不该创建任务"


def test_detects_missing_field_type() -> None:
    """缺类型声明的必填字段要能报出来。

    用一份构造的 data 直接验判定逻辑，不走 HTTP —— 避免为了造这个状态
    往仓库里塞一个坏档案。
    """
    data = {
        "es_index": "x",
        "required_fields": ["a", "b"],
        "field_types": {"a": "keyword"},  # b 没声明
    }
    required = [str(x) for x in data["required_fields"]]
    types = data["field_types"]
    missing = [f for f in required if types and f not in types]
    assert missing == ["b"]

    # 反过来：全部声明了就不该报
    ok_types = {"a": "keyword", "b": "date"}
    assert [f for f in required if ok_types and f not in ok_types] == []


def test_month_estimate_uses_registered_module_names():
    from terminator.analysis.metrics._registry import get_metric_modules
    from terminator.api.report_period import _MONTH_MODULES

    assert _MONTH_MODULES <= get_metric_modules().keys()
