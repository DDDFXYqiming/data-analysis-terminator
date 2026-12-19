from types import SimpleNamespace

from terminator.config.profile import metric_requirements_from_profile, overview_metric_ids
from terminator.render.chapter_overview import overview_preview, render_chapter_overview
from terminator.render.finding_references import finding_preview
from terminator.render.table_section import render_table_section
from terminator.report_findings import capture, summarize

METRICS = {
    "all-data": {"total": 100, "latest": {"count": 30}, "empty": None},
    "head": {"items": [{"count": 40, "share_pct": 40}, {"count": 0}], "_trace": "never show"},
    "filtered": {"matched": 70},
    "model": {"text": "unverified output", "_finding_status": "complete"},
}


def test_same_sentence_does_not_swap_denominators_and_keeps_fixed_precision():
    text = ("累计 {total}，命中 {{filtered::matched}}，末月 {all-data::latest.count}；"
            "榜首 {head::items.0.count} / {head::items.0.share_pct:pct}%，"
            "真实零 {head::items.1.count:fixed2}，缺失 {head::items.4.count}%")
    block = {"type": "findings", "title": "范围", "metric": "all-data", "items": [{"text": text}]}
    expected = ("累计 100，命中 70，末月 30；榜首 40 / 40.00%，"
                "真实零 0.00，缺失 〔字段待核对〕")
    preview = finding_preview(block, METRICS.get, fetched=True, preview_titles={}, numbering_enabled=False)
    assert preview[0]["text"] == expected
    assert preview[0]["issues"][0]["metric"] == "head"
    section = SimpleNamespace(id="s", title="真实范围")
    checks = {}
    with capture({}, checks):
        output = render_table_section({"metric_results": METRICS}, {}, section, {"sections": {"s": {"blocks": [block]}}})
    assert expected in output
    check = summarize({}, checks)["checks"][0]
    assert (check["metric"], check["sectionId"], check["reference"]) == ("head", "s", "items.4.count")
    assert "累计" not in str(check)


def test_overview_legacy_plus_nested_refs_accept_null_and_never_show_private_or_model_text():
    text = ("累计 {all-data.total}，末月 {all-data.latest.count}，头部 {head::items.0.share_pct:pct}%；"
            "空 {all-data.empty}条，私有 {head._trace}，模型 {model.text}")
    assert overview_metric_ids(text) == ("all-data", "head", "model")
    preview = overview_preview(text, METRICS.get)
    assert preview["text"] == "累计 100，末月 30，头部 40.00%；空 〔本期为空〕，私有 待核对，模型 待核对"
    checks = {}
    with capture({}, checks):
        for _ in range(2):
            assert render_chapter_overview(text, {"metric_results": METRICS},
                                          chapter=SimpleNamespace(id="chapter", title="统计范围")) == preview["text"]
    assert [(row["block"], row["sectionId"], row["metric"]) for row in checks.values()] == [
        ("章节概要", "chapter", "head"), ("章节概要", "chapter", "model")]
    assert "never show" not in str(checks) and "unverified output" not in str(checks)
    assert overview_preview("末月 {all-data.latest.count}条", {}.get, fetched=False)["text"] == "末月 〔待取数〕"


def test_defined_cross_references_are_report_dependencies_but_unrelated_and_ledger_only_are_not():
    config = {
        "metrics": {"metrics": [{"id": mid} for mid in (*METRICS, "unused")]},
        "report": {"chapters": [{"id": "ch", "sections": [{"id": "s", "metrics": ["all-data"]}]}]},
        "render": {"content_templates": {"chapter_overviews": {"ch": "{head.items.0.count}"},
            "sections": {"s": {"blocks": [{"type": "row", "blocks": [{"type": "findings", "items":
                [{"text": "{filtered::matched} {undefined::total}"}]}]},
                {"type": "findings", "ledger_only": True, "items": [{"text": "{unused::total}"}]}]}}}},
    }
    assert metric_requirements_from_profile(config).by_chapter["ch"] == ("all-data", "filtered", "head")
