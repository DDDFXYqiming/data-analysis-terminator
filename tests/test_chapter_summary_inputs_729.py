import importlib
import json

import pytest
from fastapi.testclient import TestClient

from terminator.analysis.metrics.standalone.chapter_summary import Module
from terminator.api import chapter_summary_preview
from terminator.config.schema import MetricDefinition


APP = importlib.import_module("terminator.api.app")
SUMMARY = {"id": "find", "module": "chapter_summary", "prompt": "说明 {payload}",
           "inputs": {"统计": "monthly"}, "pick": {"统计": ["items"]},
           "min_numbers": 1, "foreign_option": {"keep": True}}
MONTHLY = {"id": "monthly", "module": "terms_distribution", "field": "bucket"}
CUMULATIVE = {"id": "cumulative", "module": "terms_distribution", "field": "bucket", "scope": "all"}
DOWNSTREAM = {"id": "dependent", "module": "chapter_summary", "inputs": {"x": "find"}}


@pytest.fixture
def editor(tmp_path, monkeypatch):
    p = tmp_path / "demo"
    p.mkdir()
    metrics = p / "metrics.json"
    for file, value in {"data": {"es_index": "fixture", "target_month": "202603",
                                "required_fields": ["bucket"], "field_types": {"bucket": "keyword"}},
                        "metrics": {"metrics": [MONTHLY, CUMULATIVE, SUMMARY, DOWNSTREAM]},
                        "report": {}}.items():
        (p / f"{file}.json").write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setattr(APP, "PROFILES_DIR", tmp_path)
    return TestClient(APP.app), metrics


def test_rebind_saved_summary_preserves_unknown_options_and_rejects_stale_or_incomplete_edits(editor):
    client, metrics = editor
    url = "/api/profiles/demo/metrics"
    original = metrics.read_bytes()
    body = {"id": "find", "module": "chapter_summary", "expected_metric": json.dumps(SUMMARY),
            "inputs": {"统计": "cumulative", "当月": "monthly"},
            "params": {"pick": json.dumps({"统计": ["items", "total"], "当月": ["total"]})}}
    for alternative in (
            {"inputs": {}}, {"params": {}}, {"inputs": {"统计": "missing", "当月": "monthly"}},
            {"inputs": {"统计": "dependent", "当月": "monthly"}},
            {"inputs": {"统计": "cumulative"}},
    ):
        response = client.post(url, json={**body, **alternative})
        assert response.status_code == 400, response.text
        assert metrics.read_bytes() == original

    response = client.post(url, json=body)
    assert response.status_code == 201, response.text
    saved = json.loads(metrics.read_text())["metrics"]
    assert saved[2] == {**SUMMARY, "inputs": body["inputs"], "pick": json.loads(body["params"]["pick"])}
    assert [saved[0], saved[1], saved[3]] == [MONTHLY, CUMULATIVE, DOWNSTREAM]
    assert client.post(url, json=body).status_code == 409
    assert client.post(url, json={k: v for k, v in {**body, "id": "new"}.items()
                                 if k != "expected_metric"}).status_code == 400


def test_redacted_input_preview_uses_real_result_shapes_but_never_returns_values_from_rows_or_calls_model(editor, monkeypatch):
    client, _ = editor
    calls = []

    def fake_metrics(es, ids, config, ctx, **opts):
        calls.append((ids, config, opts))
        assert opts["skip_llm"] is True
        return {"cumulative": {"items": [{"key": "PERSON-SENSITIVE", "count": 2}],
                               "total": 4, "content": "OTHER-PRIVATE", "empty": []}}

    monkeypatch.setattr(chapter_summary_preview, "execute_metrics", fake_metrics)
    monkeypatch.setattr(Module, "_llm", lambda *a: pytest.fail("preview must not invoke summary model"))
    changed = {**SUMMARY, "inputs": {"统计": "cumulative"},
               "pick": {"统计": ["items", "total", "content", "empty", "missing"]}}
    req = {"profile": "demo", "metric": changed, "summaryInputsOnly": True}
    resp = client.post("/api/metrics/preview", json=req)
    assert resp.status_code == 200, resp.text
    assert calls[0][0] == ("cumulative",) and [d["id"] for d in calls[0][1]] == ["cumulative"]
    assert "PERSON-SENSITIVE" not in resp.text and "OTHER-PRIVATE" not in resp.text and "payload" not in resp.text
    got = resp.json()["data"]
    assert got["period"] == "2026年3月" and got["periodKind"] == "target"
    assert got["sources"][0] == {
        "alias": "统计", "metric": "cumulative", "scope": "all", "selection": "picked", "included": True,
        "searches": [],
        "fields": [
            {"field": "items", "kind": "rows", "count": 1, "summarySampled": 1},
            {"field": "total", "kind": "aggregate", "value": 4},
            {"field": "content", "kind": "hidden"},
            {"field": "empty", "kind": "empty"},
            {"field": "missing", "kind": "missing"},
        ],
    }
    assert client.post("/api/metrics/preview", json={**req, "allowLLM": True}).status_code == 400
    assert len(calls) == 1
    blocked = client.post("/api/metrics/preview", json={**req, "summaryInputsOnly": False}).json()
    assert blocked["requiresLLM"] is True and blocked["scope"]["llmCalls"] == 1


def test_redacted_preview_rejects_required_model_upstream_before_data_access(editor, monkeypatch):
    client, _ = editor
    monkeypatch.setattr(chapter_summary_preview, "execute_metrics", lambda *a, **kw: pytest.fail("must not execute"))
    req = {"profile": "demo", "summaryInputsOnly": True, "metric": {
        **SUMMARY, "id": "new_finding", "inputs": {"由模型生成": "find"},
    }}
    got = client.post("/api/metrics/preview", json=req)
    assert got.status_code == 400 and "未取得真实摘要输入" in got.text


def test_target_month_is_not_stated_as_the_period_of_unbounded_inputs(monkeypatch):
    summary = Module()

    def run(prompt, payload, _):
        assert "实际统计账期" not in payload
        assert payload["方案目标月份（不代表所有上游的数据范围）"] == "2026年3月"
        assert "不能代替上游累计期" in prompt
        return "说明"

    monkeypatch.setattr(summary, "_llm", run)
    result = summary.normalize(
        MetricDefinition(id="test", module="chapter_summary", inputs={"x": "cumulative"},
                         params={"prompt": "说明", "min_numbers": 1}),
        {}, {"data_profile": {"target_month": "202603"}, "metric_inputs": {"x": {"total": 4}}},
    )
    assert result["text"] == "说明"


def test_summary_plan_does_not_drop_the_configured_hotspot_upstream(tmp_path):
    # Standalone hotspot trials intentionally omit interpretation; summary trials
    # must keep their declared dependencies so their input scope matches report runs.
    from terminator.api.modules import preview_plan

    facts = {"id": "theme_facts", "module": "topic_facts"}
    annotation = {"id": "annotation", "module": "chapter_summary"}
    hotspots = {"id": "hotspot", "module": "topic_hotspots",
                "inputs": {"facts": "theme_facts", "assessment": "annotation"}, "meaning_prompt": "说明"}
    settings = {"data": {}, "metrics": {"metrics": [facts, annotation, hotspots]}}
    summary = {**SUMMARY, "inputs": {"热点":"hotspot"}}
    scope = preview_plan("demo", summary, profiles_dir=tmp_path, profile_config=settings)
    assert {d["id"] for d in scope.metrics} == {"find", "hotspot", "theme_facts", "annotation"}
    assert scope.llm_ids == {"find", "hotspot", "annotation"}
    standalone = preview_plan("demo", hotspots, profiles_dir=tmp_path, profile_config=settings)
    assert {d["id"] for d in standalone.metrics} == {"hotspot", "theme_facts"}
    assert not standalone.llm_ids


def test_redacted_coverage_preview_does_not_substitute_ranked_share_for_tag_hit(monkeypatch):
    from terminator.analysis.metrics.standalone.topic_coverage import Module as Coverage

    source = {"id": "coverage", "module": "topic_coverage", "display_top_n": 1}
    values = Coverage().normalize(
        MetricDefinition(id="coverage", module="topic_coverage", params={"display_top_n": 1}), {},
        {"metric_inputs": {"facts": {
            "sample_size": 20, "ranked": [{"count": 7}, {"count": 4}, {"count": 3}],
            "label_counts": {"不需披露的命中名称": 14, "不需披露的兜底名称": 6},
            "fallback_labels": ["不需披露的兜底名称"], "emerging": [],
        }}},
    )
    monkeypatch.setattr(chapter_summary_preview, "execute_metrics", lambda *a, **k: {"coverage": values})
    target = {**SUMMARY, "inputs": {"标签": "coverage"},
              "pick": {"标签": ["top_coverage", "label_coverage.matched_pct"]}}
    result = chapter_summary_preview.preview_summary_inputs(target, [source], None, {}, None, set())
    assert result["sources"][0]["coverage"] == {
        "真实标签命中率": "70.00%", "前 N 个主题合计占比（不是标签命中率）": "35.00%",
    }
    assert "不需披露" not in json.dumps(result, ensure_ascii=False)

def test_real_search_rules_explain_denominator_filter_and_rank_without_leaking_values():
    search = {"query": {"bool": {
        "filter": [{"term": {"month": "REDACTED_MONTH"}}, {"exists": {"field":"category"}}],
        "must_not": [{"terms": {"group": ["REDACTED_LABEL"]}}],
    }}, "aggs": {"first": {"terms": {"size": 2, "field": "category", "exclude": ["REDACTED_BUCKET"]}}}}
    result = {"hits":{"total":{"value": 12,"relation":"eq"}}, "aggregations":{
        "first":{"sum_other_doc_count": 4,"doc_count_error_upper_bound": 0},
    }}
    got = chapter_summary_preview._es_scope(search, result)
    assert got == {"matchedDocuments": 12, "filters": [
        ("filter","term","month"), ("filter","exists","category"), ("must_not","terms","group"),
    ], "ranking": [{"limit": 2, "fields":["category"],"countErrorBound": 0,
                    "unlistedBucketDocuments": 4, "includesOrExcludes": True, "depth": 0}]}
    assert "REDACTED" not in json.dumps(got)
