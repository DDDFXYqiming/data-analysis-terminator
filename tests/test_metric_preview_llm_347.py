from __future__ import annotations

import inspect

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.api import modules as modules_module

#: `terminator.api.app` 这个**模块名**被同名的 FastAPI 实例遮蔽了
#: （`app = create_app()` 在模块末尾），所以要拿模块得走 importlib。
import importlib

app_module = importlib.import_module("terminator.api.app")


# ---------------------------------------------------------------- 默认不放行


def test_preview_request_defaults_to_no_llm():
    """`allowLLM` 默认必须是 False。

    画布加载、切块、改参数都会顺手调这个端点 —— 默认 True 就会在那条路上
    偷发推理请求，而用户根本没点过任何按钮。
    """
    req = app_module.PreviewRequest(profile="p", metric={"module": "period_summary"})
    assert req.allowLLM is False


def test_run_metric_preview_defaults_to_no_llm():
    signature = inspect.signature(modules_module.run_metric_preview)
    assert signature.parameters["allow_llm"].default is False


# ------------------------------------------------------------ 派生指标要真跑


def test_metric_definition_receives_inputs():
    source = inspect.getsource(modules_module.run_metric_preview)
    assert "inputs=" in source, "run_metric_preview 必须把 inputs 传给 MetricDefinition"


def test_preview_scope_lists_upstream():
    """确认框要能看到上游依赖，不能只报目标自己。"""
    scope = app_module._llm_preview_scope(
        "mock_library",
        {
            "id": "lib_theme_assessment",
            "module": "topic_assessment",
            "inputs": {"facts": "lib_theme_facts"},
        },
    )
    ids = [item["id"] for item in scope["items"]]
    assert ids[0] == "lib_theme_assessment"
    assert ids[1] == "lib_theme_facts"
    assert scope["items"][0]["role"] == "target"
    assert scope["items"][1]["role"] == "upstream"


def test_preview_scope_counts_llm_modules():
    """`llmCalls` 只数真正要调模型的那些，不是数条目数。"""
    scope = app_module._llm_preview_scope(
        "mock_library",
        {
            "id": "lib_theme_assessment",
            "module": "topic_assessment",
            "inputs": {"facts": "lib_theme_facts"},
        },
    )
    llm_items = [i for i in scope["items"] if i.get("requiresLLM") is True]
    assert scope["llmCalls"] == len(llm_items)
    assert scope["llmCalls"] >= 1


def test_preview_scope_reports_missing_upstream():
    """上游在档案里找不到时要标出来，别假装调用次数是准的。"""
    scope = app_module._llm_preview_scope(
        "mock_library",
        {"id": "x", "module": "topic_assessment", "inputs": {"facts": "no_such_metric"}},
    )
    missing = [i for i in scope["items"] if i["role"] == "missing"]
    assert missing and missing[0]["id"] == "no_such_metric"
    assert scope["complete"] is False


def test_preview_scope_survives_unknown_profile():
    """档案读不到时也要能出确认框 —— 否则用户连「要不要调」都看不到。"""
    scope = app_module._llm_preview_scope("no_such_profile_347", {"id": "a", "module": "period_summary"})
    assert scope["items"][0]["id"] == "a"
    assert scope["llmCalls"] >= 1


# ------------------------------------------------------------------ 模块口径


def test_llm_modules_are_flagged():
    """确实需要模型的模块必须被识别出来 —— 漏一个就会静默放行一次推理。"""
    for name in ("period_summary", "topic_assessment", "checklist"):
        inst = metric_module(name)
        assert inst is not None, name
        assert getattr(inst, "REQUIRES_LLM", False) is True, name


def test_plain_module_is_not_flagged():
    from terminator.analysis.metrics._registry import get_metric_modules

    plain = [
        name
        for name, inst in get_metric_modules().items()
        if not getattr(inst, "REQUIRES_LLM", False)
    ]
    assert plain, "注册表里居然没有普通统计模块"
    for name in plain[:5]:
        assert getattr(metric_module(name), "REQUIRES_LLM", False) is False, name


# -------------------------------------------------------------- 不碰整份报告


def test_preview_does_not_start_report_job():
    source = inspect.getsource(modules_module.run_metric_preview)
    assert "reports/run" not in source
    assert "generate_report" not in source
