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


def test_bound_facts_and_unverified_assertions_are_distinguished_in_preview_and_report():
    from terminator.render.finding_references import finding_preview

    section = SimpleNamespace(id="check", title="分类")
    metrics = {
        "numbers": {"count": 100, "empty": None, "zero": 0, "items": [{"share_pct": 40}]},
        "model": {"text": "模型说头部覆盖率为70%，且已证明由培训导致。", "_finding_status": "complete"},
    }
    block = {"type": "findings", "title": "重点说明", "items": [
        {"text": "总量 {numbers::count}条，绑定覆盖率 {numbers::items.0.share_pct:pct}%，{text} 手写覆盖率70%。", "metric": "model"},
        {"text": "仅统计当月，已按工单去重，以全量为分母。", "metric": "numbers"},
        {"text": "零值 {zero}条，空值 {empty}%；失效 {missing}%。", "metric": "numbers"},
        {"text": "模型说头部覆盖率为70%，且已证明由培训导致。", "metric": "model"},
        {"metric": "model"},
        {"text": "本节按顺序列出核对事项。", "metric": "numbers"},
    ]}
    rows = finding_preview(block, metrics.get, fetched=True, preview_titles={}, numbering_enabled=False)
    assert rows[0]["text"] == (
        "总量 100条，绑定覆盖率 40.00%，模型说头部覆盖率为70%，且已证明由培训导致。"
        "〔模型解读待核对〕 手写覆盖率70%。〔手写内容待核对〕")
    assert {x["ref"] for x in rows[0]["issues"]} == {"固定数字", "模型解读"}
    assert {x["ref"] for x in rows[1]["issues"]} == {"统计期间", "去重或分母口径"}
    assert rows[2]["text"] == "零值 0条，空值 〔本期为空〕；失效 〔字段待核对〕。"
    assert [x["kind"] for x in rows[2]["issues"]] == ["invalid_reference"]
    assert {x["ref"] for x in rows[3]["issues"]} == {"固定数字", "因果断言"}
    assert rows[4]["text"].endswith("〔模型解读待核对〕")
    assert not rows[5]["issues"]

    observed, checks = {}, {}
    with capture(observed, checks):
        output = render_table_section({"metric_results": metrics}, {}, section,
                                      {"sections": {section.id: {"blocks": [block]}}})
    assert rows[0]["text"] in output
    assert output.count("〔模型解读待核对〕") == 2
    review = summarize(observed, checks)
    assert review["expected"] == 1 and not review["missing"]
    assert "第 1 条 · 模型解读" in str(review) and "第 5 条 · 模型解读" in str(review)
    assert "第 4 条 · 因果断言" in str(review)
    assert "固定数字" in str(review) and "手写覆盖率70%" not in str(review)
    assert "培训导致" not in str(review)
    assert recorded_review({"mock": False, "finding_review": review}) == review


def test_finding_that_copies_model_text_without_binding_is_not_model_output():
    section = SimpleNamespace(id="check", title="分类")
    metrics = {"model": {"text": "已按案件去重。", "_finding_status": "complete"}}
    block = {"type": "findings", "items": [{"text": "已按案件去重。", "metric": "model"}]}
    observed, checks = {}, {}
    with capture(observed, checks):
        output = render_table_section({"metric_results": metrics}, {}, section,
                                      {"sections": {section.id: {"blocks": [block]}}})
    assert "已按案件去重。〔手写内容待核对〕" in output and "模型解读" not in output
    assert summarize(observed, checks)["expected"] == 0


def test_missing_model_does_not_become_a_model_interpretation_or_modify_valid_facts():
    section = SimpleNamespace(id="check", title="分类")
    metrics = {"model": {"text": "", "_finding_notice": "模型本期不可用。", "_finding_status": "model_unavailable"},
               "counts": {"total": 0}}
    block = {"type": "findings", "items": [{"text": "{counts::total}件，{{text}}", "metric": "model"}]}
    observed, checks = {}, {}
    with capture(observed, checks):
        output = render_table_section({"metric_results": metrics}, {}, section,
                                      {"sections": {section.id: {"blocks": [block]}}})
    assert "0件，模型本期不可用。" in output and "模型解读待核对" not in output
    assert summarize(observed, checks) == {
        "expected": 1, "missing": [{"sectionId": "check", "sectionTitle": "分类", "metric": "model",
                                    "reason": "model_unavailable"}]}
