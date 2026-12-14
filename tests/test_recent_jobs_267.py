from __future__ import annotations

import importlib
import time

import pytest
from fastapi.testclient import TestClient

# `terminator.api.app` 里的 `app` 是 FastAPI 实例，不是模块 ——
# 要拿模块本身（里面有 `_jobs` / `_jobs_lock`）得走 importlib。
app_module = importlib.import_module("terminator.api.app")


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app_module.app)


@pytest.fixture()
def clean_jobs():
    """每个用例前后都把内存任务表清空，避免互相干扰。"""
    with app_module._jobs_lock:
        saved = dict(app_module._jobs)
        app_module._jobs.clear()
    try:
        yield
    finally:
        with app_module._jobs_lock:
            app_module._jobs.clear()
            app_module._jobs.update(saved)


def _job(job_id: str, profile: str, status: str, *, progress: int = 0, created: float | None = None) -> dict:
    return {
        "id": job_id,
        "profile": profile,
        "status": status,
        "progress": progress,
        "logs": ["some log line"],
        "outputs": [{"name": "a.md", "size": 10}],
        "error": None,
        "createdAt": created if created is not None else time.time(),
        "finishedAt": None,
        "configStamp": {"x": 1},
    }


def test_returns_jobs_of_requested_profile_only(client: TestClient, clean_jobs) -> None:
    """必须按 profile 过滤 —— 否则用户会拿 A 的进度解释 B 的页面。"""
    with app_module._jobs_lock:
        app_module._jobs["aaa"] = _job("aaa", "mock_library", "running", progress=25)
        app_module._jobs["bbb"] = _job("bbb", "mock_cafe", "running", progress=80)

    res = client.get("/api/reports/jobs", params={"profile": "mock_library"})
    assert res.status_code == 200
    body = res.json()
    ids = [item["id"] for item in body["jobs"]]
    assert ids == ["aaa"], f"串档案了：{ids}"


def test_newest_first(client: TestClient, clean_jobs) -> None:
    """最新在前 —— 前端要拿第一条当「当前任务」。"""
    now = time.time()
    with app_module._jobs_lock:
        app_module._jobs["old"] = _job("old", "p", "done", created=now - 100)
        app_module._jobs["new"] = _job("new", "p", "running", created=now)

    body = client.get("/api/reports/jobs", params={"profile": "p"}).json()
    assert [item["id"] for item in body["jobs"]] == ["new", "old"]


def test_summary_has_no_logs(client: TestClient, clean_jobs) -> None:
    """列表不塞日志：刷新时请求会变大好几倍，日志等真要看时再拉。"""
    with app_module._jobs_lock:
        app_module._jobs["aaa"] = _job("aaa", "p", "running")

    item = client.get("/api/reports/jobs", params={"profile": "p"}).json()["jobs"][0]
    assert "logs" not in item
    assert item["outputs"] == 1, "输出数量要给，前端用来判断「完成了几个文件」"


def test_empty_profile_rejected(client: TestClient, clean_jobs) -> None:
    """空 profile 是调用方写错了，明确 400 比返回全部任务安全。"""
    res = client.get("/api/reports/jobs", params={"profile": "  "})
    assert res.status_code == 400


def test_no_jobs_returns_empty_list(client: TestClient, clean_jobs) -> None:
    """服务重启过、任务表空了：返回空列表，不是 404。

    前端据此静默处理 —— 弹「找不到任务」对用户没有意义。
    """
    res = client.get("/api/reports/jobs", params={"profile": "nothing_here"})
    assert res.status_code == 200
    assert res.json()["jobs"] == []


def test_limit_is_capped(client: TestClient, clean_jobs) -> None:
    """limit 夹在 1..20 —— 别让一次请求把几百条都拽出来。"""
    now = time.time()
    with app_module._jobs_lock:
        for i in range(30):
            app_module._jobs[f"j{i}"] = _job(f"j{i}", "p", "done", created=now + i)

    body = client.get("/api/reports/jobs", params={"profile": "p", "limit": 999}).json()
    assert len(body["jobs"]) <= 20


def test_running_job_id_is_the_same_one(client: TestClient, clean_jobs) -> None:
    with app_module._jobs_lock:
        app_module._jobs["the-one"] = _job("the-one", "p", "running", progress=40)

    body = client.get("/api/reports/jobs", params={"profile": "p"}).json()
    assert body["jobs"][0]["id"] == "the-one"
    assert body["jobs"][0]["status"] == "running"
    assert body["jobs"][0]["progress"] == 40
