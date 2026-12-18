from __future__ import annotations

import importlib
import inspect

from terminator.api import modules as modules_module

app_module = importlib.import_module("terminator.api.app")


def test_preview_request_defaults_to_no_llm():
    req = app_module.PreviewRequest(profile="p", metric={"module": "period_summary"})
    assert req.allowLLM is False


def test_run_metric_preview_defaults_to_no_llm():
    signature = inspect.signature(modules_module.run_metric_preview)
    assert signature.parameters["allow_llm"].default is False


def test_preview_scope_lists_upstream():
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
    scope = app_module._llm_preview_scope(
        "mock_library",
        {"id": "x", "module": "topic_assessment", "inputs": {"facts": "no_such_metric"}},
    )
    missing = [i for i in scope["items"] if i["role"] == "missing"]
    assert missing and missing[0]["id"] == "no_such_metric"
    assert scope["complete"] is False


def test_preview_scope_survives_unknown_profile():
    scope = app_module._llm_preview_scope("no_such_profile_347", {"id": "a", "module": "period_summary"})
    assert scope["items"][0]["id"] == "a"
    assert scope["llmCalls"] >= 1
