"""校验失败不应冒充通过；保留原文、定位到指标且不泄露下游错误。"""
from __future__ import annotations

import logging
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from terminator.analysis.metrics import standalone
from terminator.analysis.metrics.standalone.chapter_summary import Module
from terminator.config.schema import MetricDefinition
from terminator.render.table_section import render_table_section

NOTICE = "本节术语校验未完成"
RAW = "本期文学类有四条。"


def metric(**params):
    return MetricDefinition(
        id="summary_24", module="chapter_summary", inputs={"分类": "by_kind"},
        params={"chapter_id": "ch_two", "min_numbers": 0, "prompt": "概述", "verify_terms": True, **params},
    )


def install(monkeypatch, result):
    check = Mock(side_effect=result) if isinstance(result, Exception) else Mock(return_value=result)
    checker = SimpleNamespace(check_terminology=check, _known=lambda ctx: [], DEFAULT_TAG_FIELDS=["tag"])
    monkeypatch.setattr(standalone, "terminology_check", checker, raising=False)
    return check


@pytest.mark.parametrize("error", [
    "no_index", "no_checker", "query_failed", "invalid_response", "empty_response", "explicit_error",
])
def test_missing_verification_is_visible_in_log_and_report(monkeypatch, caplog, error):
    module = Module()
    monkeypatch.setattr(module, "_llm", lambda *args: RAW)
    context = {"es_index": "local_books", "es": object()}
    if error == "no_index":
        context.pop("es_index")
    elif error == "no_checker":
        monkeypatch.delattr(standalone, "terminology_check", raising=False)
        monkeypatch.setitem(sys.modules, standalone.__name__ + ".terminology_check", None)
    else:
        install(monkeypatch, {
            "query_failed": RuntimeError("SENSITIVE_PRIVATE_LOG"),
            "invalid_response": None,
            "empty_response": {"text": "  "},
            "explicit_error": {"ok": False, "text": "不可采用", "error": "SENSITIVE_PRIVATE_LOG"},
        }[error])
    with caplog.at_level(logging.WARNING, logger="terminator"):
        result = module.normalize(metric(), {}, context)
    assert result["text"].startswith(RAW) and result["text"].count(NOTICE) == 1
    warnings = [record.getMessage() for record in caplog.records if NOTICE in record.getMessage()]
    assert len(warnings) == 1 and "summary_24" in warnings[0] and "ch_two" in warnings[0]
    assert "SENSITIVE_PRIVATE_LOG" not in caplog.text + result["text"] and RAW not in caplog.text
    config = {"sections": {"s": {"findings": {"items": [{"metric": "summary_24", "text": "{text}"}]}}}}
    body = render_table_section({"metric_results": {"summary_24": result}}, {}, SimpleNamespace(id="s", title="分类"), config)
    assert RAW in body and body.count(NOTICE) == 1


def test_success_uses_checked_text_and_passes_the_intended_fields(monkeypatch, caplog):
    check = install(monkeypatch, {"text": "校验过的内容。"})
    es = object()
    result = Module()._verified(RAW, {"es_index": "local_books", "es": es},
                                metric(content_field="brief", tag_fields=["label"]))
    assert result == "校验过的内容。" and NOTICE not in caplog.text
    check.assert_called_once_with(RAW, es, "local_books", known=[], field="brief", tag_fields=["label"])


@pytest.mark.parametrize(("enabled", "text"), [(False, RAW), ("false", RAW), (True, "")])
def test_no_spurious_warning_for_opt_out_or_no_text(monkeypatch, caplog, enabled, text):
    check = install(monkeypatch, RuntimeError("不应调用"))
    module = Module()
    monkeypatch.setattr(module, "_llm", lambda *args: text)
    result = module.normalize(metric(verify_terms=enabled), {}, {"es_index": "books", "es": object()})
    assert result["text"] == text and NOTICE not in caplog.text
    check.assert_not_called()


@pytest.mark.parametrize("reply", [
    TimeoutError("SENSITIVE_PRIVATE_LOG"), {"count": 0, "_shards": {"failed": 1}},
    {"count": 1, "timed_out": True}, {}, {"count": -1},
])
def test_incomplete_counts_are_not_evidence_of_absence(reply, caplog):
    from terminator.analysis.metrics.standalone.terminology_check import check_terminology

    es = Mock()
    if isinstance(reply, Exception):
        es.count.side_effect = reply
    else:
        es.count.return_value = reply
    original = "主题是虚构书屋。这段正文足够长，可以判断有错误的查询不应该被当成成功的零命中。"
    result = check_terminology(original, es, "fake_books", tag_fields=["category"])
    assert result["checked_terms"] == 0 and result["query_errors"] == 1
    assert result["text"] == original and result["dropped_terms"] == []
    rendered = Module()._verified(original, {"es_index": "fake_books", "es": es}, metric(tag_fields=["category"]))
    assert rendered == original + "（本节术语校验未完成）"
    assert "SENSITIVE_PRIVATE_LOG" not in caplog.text


def test_partial_failure_is_not_a_true_zero_and_retry_does_not_reuse_old_counts():
    from terminator.analysis.metrics.standalone.terminology_check import check_terminology

    es = Mock()
    text = "主题是科普。主要是文学。"
    es.count.side_effect = [{"count": 1}, TimeoutError(), {"count": 0}]
    result = check_terminology(text, es, "shared_index", tag_fields=["category"])
    assert result["checked_terms"] == 1 and result["query_errors"] == 1
    assert not result["dropped_terms"]
    es.count.side_effect = [TimeoutError(), TimeoutError(), {"count": 1}]
    again = check_terminology(text, es, "shared_index", tag_fields=["category"])
    assert again["checked_terms"] == 1 and again["query_errors"] == 1
    assert es.count.call_count == 6


def test_real_absence_still_removes_the_unsubstantiated_clause():
    from terminator.analysis.metrics.standalone.terminology_check import check_terminology

    es = Mock()
    es.count.return_value = {"count": 0, "_shards": {"failed": 0}}
    keep = "本月图书馆累计借阅达两千册，主要分馆均实现增长，读者持续增加而借阅结构基本稳定。"
    result = check_terminology("主题是科普。" + keep, es, "fixture_index", tag_fields=["category"])
    assert result["checked_terms"] == 1 and result["query_errors"] == 0
    assert result["text"] == keep and result["dropped_terms"][0]["term"] == "科普"


def test_tag_query_can_recover_via_raw_hit_but_no_budget_is_not_a_hit():
    from terminator.analysis.metrics.standalone.terminology_check import check_terminology

    es = Mock()
    es.count.side_effect = [TimeoutError(), {"count": 2}, {"count": 0}]
    result = check_terminology("主题是科普。主要是文学。", es, "raw_index", max_raw=1, tag_fields=["category"])
    assert result["checked_terms"] == 1 and result["query_errors"] == 0
    assert result["skipped_terms"] == 1 and not result["dropped_terms"]
