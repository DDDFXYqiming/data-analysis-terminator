from types import SimpleNamespace

import pytest

from terminator.analysis.metrics.standalone import chapter_summary
from terminator.api.archive_selection import select_archive
from terminator.config.schema import MetricDefinition
from terminator.render.table_section import render_table_section
from terminator.report_findings import capture, recorded_review, summarize
from terminator.report_history import describe_report_dir, write_manifest


@pytest.mark.parametrize(
    "numbers,prompt,configured,answer,expected",
    [
        (0, "分析", True, "不要调用", "insufficient_data"),
        (2, "", True, "不要调用", "prompt_missing"),
        (2, "分析", False, None, "model_missing"),
        (2, "分析", True, None, "model_unavailable"),
        (2, "分析", True, "", "model_empty"),
        (2, "分析", True, "本期有两类记录。", "complete"),
    ],
)
def test_chapter_summary_records_reason(monkeypatch, numbers, prompt, configured, answer, expected):
    model = chapter_summary.Module()
    def run(*args):
        assert answer != "不要调用"
        return answer
    monkeypatch.setattr(model, "_llm", run)
    monkeypatch.setattr(chapter_summary, "get_llm_client", lambda: SimpleNamespace(is_available=configured))
    definition = MetricDefinition(id="finding", module="chapter_summary", inputs={"统计": "orders"}, params={"min_numbers": 1, "prompt": prompt})
    result = model.normalize(definition, {}, {"metric_inputs": {"统计": {"items": [{"count": 2}] * numbers}}})
    assert result["_finding_status"] == expected
    assert bool(result["text"]) == (expected == "complete")
    assert ("_finding_notice" in result) == (expected != "complete")


def test_only_rendered_findings_are_counted_and_formats_are_deduplicated(tmp_path):
    notices = {"missing": {"_finding_status": "model_unavailable", "_finding_notice": "模型服务不可用"},
               "ready": {"_finding_status": "complete", "text": "本文是已生成的发现。"},
               "unused": {"_finding_status": "prompt_missing", "_finding_notice": "未配置"}}
    profile = {"sections": {"sales": {"blocks": [
        {"type": "findings", "metric": "unused", "items": [{"text": "固定正文"}]},
        {"type": "row", "blocks": [{"type": "findings", "metric": "missing", "items": [{"text": "结论：{text}"}]}]},
        {"type": "findings", "metric": "unused", "ledger_only": True, "items": [{}]},
    ], "findings": {"metric": "ready", "items": [{}]}}}}
    observed = {}
    with capture(observed):
        for target in ("markdown", "html", "docx"):
            result = render_table_section({"metric_results": notices}, {}, SimpleNamespace(id="sales", title="销售统计"),
                                          {**profile, "_output_target": target})
            assert "结论：模型服务不可用" in result and "本文是已生成的发现。" in result
    summary = summarize(observed)
    assert summary == {"expected": 2, "missing": [{"sectionId": "sales", "sectionTitle": "销售统计",
                                                    "metric": "missing", "reason": "model_unavailable"}]}
    directory = tmp_path / "report_fixture"
    file = directory / "html" / "report.html"
    file.parent.mkdir(parents=True)
    file.write_text("<h1>合成样例</h1>", encoding="utf-8")
    write_manifest(directory, profile="fixture", outputs={"html": file}, extra={"mock": False, "finding_review": summary})
    assert describe_report_dir(directory)["findingGaps"] == 1
    assert select_archive(tmp_path, "fixture", directory.name, "html", file.name)[0].findingReview == summary
    assert recorded_review({"mock": True, "finding_review": summary}) is None
    assert recorded_review({"mock": False}) is None
    assert recorded_review({"mock": False, "finding_review": {"expected": 0, "missing": []}}) is None
