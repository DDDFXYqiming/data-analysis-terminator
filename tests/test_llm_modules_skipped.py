from __future__ import annotations

from typing import Any

import pytest

from terminator.analysis.metrics.execution import execute_metrics


class _ExplodingModule:
    module = "fake_llm_module"
    PARAM_KEYS: tuple[str, ...] = ()
    REQUIRES_LLM = True

    def build_query(self, definition, context):
        return {"query": {"match_all": {}}}

    def normalize(self, definition, response, context):
        raise AssertionError(
            "REQUIRES_LLM=True 的模块不该在 preview 里被 normalize —— "
            "它会在这一步同步调大模型"
        )


class _CheapModule:
    module = "fake_cheap_module"
    PARAM_KEYS: tuple[str, ...] = ()

    def build_query(self, definition, context):
        return {"query": {"match_all": {}}}

    def normalize(self, definition, response, context):
        return {"ok": True}


class _FakeES:
    def msearch(self, index: str, searches: list[Any]):
        n = len(searches) // 2
        return {"responses": [{"hits": {"total": {"value": 0}, "hits": []}}] * n}

    def search(self, index: str, body: dict):
        return {"hits": {"total": {"value": 0}, "hits": []}}

    def scroll(self, scroll_id: str, scroll: str):
        return {"hits": {"hits": []}}

    def clear_scroll(self, scroll_id: str):
        return {}


@pytest.fixture()
def patched_registry(monkeypatch):
    from terminator.analysis.metrics import _registry

    mapping = {
        "fake_llm_module": _ExplodingModule(),
        "fake_cheap_module": _CheapModule(),
    }
    monkeypatch.setattr(_registry, "metric_module", lambda name: mapping.get(name))
    monkeypatch.setattr(
        "terminator.analysis.metrics.execution.metric_module",
        lambda name: mapping.get(name),
    )
    return mapping


def test_llm_module_is_skipped_not_normalized(patched_registry):
    metrics_config = [
        {"id": "llm_metric", "module": "fake_llm_module"},
        {"id": "cheap_metric", "module": "fake_cheap_module"},
    ]

    results = execute_metrics(
        _FakeES(),
        ("llm_metric", "cheap_metric"),
        metrics_config,
        {"es_index": "test-index"},
        skip_llm=True,
    )

    assert results["cheap_metric"] == {"ok": True}

    assert "_error" in results["llm_metric"], (
        "跳过的指标要留下原因，否则前端只能显示空白，用户不知道为什么没数"
    )
    assert "大模型" in results["llm_metric"]["_error"]


def test_llm_module_runs_when_not_preview(patched_registry):
    metrics_config = [{"id": "llm_metric", "module": "fake_llm_module"}]

    with pytest.raises(RuntimeError, match="被 normalize"):
        execute_metrics(
            _FakeES(),
            ("llm_metric",),
            metrics_config,
            {"es_index": "test-index"},
        )


def test_real_llm_modules_are_marked():
    import ast
    import inspect

    from terminator.analysis.metrics import metric_module

    known_llm_modules = [
        "checklist",
        "period_summary",
        "topic_assessment",
        "top_topics",
        "suggestions",
        "root_causes",
    ]
    known_plain_modules = ["topic_facts"]

    def calls_llm(module) -> bool:
        source = inspect.getsource(inspect.getmodule(type(module)))
        return any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "chat"
            for node in ast.walk(ast.parse(source))
        )

    for name in known_llm_modules:
        module = metric_module(name)
        assert module is not None, f"{name} 没注册"
        assert calls_llm(module), (
            f"{name} 列在 known_llm_modules 里，但源码里找不到调模型的痕迹 —— "
            "要么它被重写成纯聚合了（把它挪到 known_plain_modules），"
            "要么探测标记漏了新写法（补 llm_markers）"
        )
        assert getattr(module, "REQUIRES_LLM", False) is True, (
            f"{name} 在 normalize 里调大模型，必须标 REQUIRES_LLM=True"
        )

    for name in known_plain_modules:
        module = metric_module(name)
        assert module is not None, f"{name} 没注册"
        assert not calls_llm(module), (
            f"{name} 又开始调模型了 —— 必须标 REQUIRES_LLM=True，"
            "并将它列入 known_llm_modules。"
        )


def test_ordinary_modules_are_not_marked():
    from terminator.analysis.metrics import metric_module

    for name in ("count_total", "date_range", "terms_distribution"):
        module = metric_module(name)
        assert module is not None, f"{name} 没注册"
        assert not getattr(module, "REQUIRES_LLM", False), (
            f"{name} 不调大模型，不该标 REQUIRES_LLM"
        )
