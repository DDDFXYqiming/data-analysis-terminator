from types import SimpleNamespace

from terminator.render.finding_references import resolve_finding_text
from terminator.render.table_section import render_table_section
from terminator.report_findings import capture, recorded_review, summarize


def test_findings_never_attach_real_units_to_pending_or_empty_values():
    metric = "share"
    data = {"real": 0, "empty": None}
    result = resolve_finding_text(
        "零 {real:pct}%；缺 {gone:pct}%；合法空 {empty} 小时；普通 {real}条",
        data, metric=metric,
    )
    assert result["text"] == "零 0.00%；缺 〔字段待核对〕；合法空 〔本期为空〕；普通 0条"
    assert result["issues"][0]["ref"] == "gone"
    assert result["issues"][0]["kind"] == "invalid_reference"
    assert len(result["issues"]) == 1
    assert resolve_finding_text("{real}万", {}, metric=metric, fetched=False)["text"] == "〔待取数〕"
    assert resolve_finding_text("{real}%", {}, metric=metric)["issues"][0]["kind"] == "missing_data"


def test_report_review_locates_checks_without_copying_report_text():
    section = SimpleNamespace(id="check", title="分类")
    metrics = {
        "numbers": {"count": 100, "items": [{"share_pct": 40}]},
        "model": {"text": "不进入检查清单的模型原文", "_finding_status": "complete"},
    }
    block = {"type": "findings", "title": "范围摘要", "items": [
        {"text": "坏绑定 {missing}%", "metric": "numbers"},
        {"text": "未取数 {share}%", "metric": "unavailable"},
        {"text": "有效事实 {count}", "metric": "numbers"},
        {"text": "{text}", "metric": "model"},
    ]}
    observed, checks = {}, {}
    with capture(observed, checks):
        for fmt in ("markdown", "html", "docx"):
            output = render_table_section({"metric_results": metrics}, {}, section,
                                          {"sections": {section.id: {"blocks": [block]}}, "_output_target": fmt})
            assert "坏绑定 〔字段待核对〕" in output and "〔字段待核对〕%" not in output
            assert "有效事实 100" in output and "不进入检查清单的模型原文〔模型解读待核对〕" in output
    review = summarize(observed, checks)
    assert review["expected"] == 1 and not review["missing"]
    assert [x["kind"] for x in review["checks"]] == ["invalid_reference", "missing_data", "manual_review"]
    assert all(x["block"] == "范围摘要" and x["sectionId"] == "check" for x in review["checks"])
    assert "坏绑定" not in str(review) and "不进入检查清单的模型原文" not in str(review)
    assert recorded_review({"mock": False, "finding_review": review}) == review
    assert recorded_review({"mock": False, "finding_review": {
        "expected": 0, "missing": [], "checks": review["checks"][:1],
    }}) is not None
