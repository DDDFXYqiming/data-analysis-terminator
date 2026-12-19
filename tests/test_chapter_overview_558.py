from pathlib import Path
from types import SimpleNamespace

from terminator.config.profile import load_metric_requirements
from terminator.render.chapter_overview import overview_metric_ids, overview_values, render_chapter_overview
from terminator.render.markdown import build_markdown_content


def test_overview_only_resolves_matching_scalar_metric():
    text = "已对照 {first.count}；不是 {other.count}，{first.zero} 条未验。"
    data = {"metric_results": {"first": {"count": 10000, "zero": 0}, "other": {"count": []}}}
    assert overview_metric_ids(text) == ("first", "other")
    assert render_chapter_overview(text, data) == "已对照 10,000；不是 待核对，0 条未验。"
    assert render_chapter_overview(" \n ", data) == ""
    assert overview_values({"m":{"bool":False,"bad":float("nan"),"_trace":1}}) == {"m":{"bool":"否"}}


def test_overview_visible_before_first_section_in_full_and_chapter_markdown():
    chapter = SimpleNamespace(id="ch", title="本章", number=1, sections=[])
    spec = SimpleNamespace(chapters=[chapter], chapter=lambda _: chapter)
    for key in (None,"ch"):
        out = build_markdown_content(spec, SimpleNamespace(chapter_id=key), {"metric_results":{"sales":{"total":7}}}, {},
                                     {"chapter_overviews":{"ch":"总计 {sales.total}"}})
        assert "本章" in out and "总计 7" in out
        empty = build_markdown_content(spec, SimpleNamespace(chapter_id=key), {}, {},
                                       {"chapter_overviews":{"ch":"    "}})
        assert "总计" not in empty and "本章" not in empty


def test_overview_dependencies_include_defined_metrics_not_unknown_keys(tmp_path):
    def write(name, value):
        import json
        Path(tmp_path, name+".json").write_text(json.dumps(value))
    write("data", {"adapter":"raw"})
    write("report", {"chapters":[{"id":"ch","title":"报告 1","sections":[{"id":"s","renderer":"table_section","metrics":[]}]}]})
    write("render", {"content_templates":{"chapter_overviews":{"ch":"{used.total} {unknown.total}"}}})
    write("metrics", {"metrics":[{"id":"used","module":"total_count"},{"id":"unused","module":"total_count"}]})
    assert load_metric_requirements(str(tmp_path)).by_chapter["ch"] == ("used",)


def test_overview_uses_field_provenance_but_flags_authored_scope_without_leaking_copy():
    from terminator.render.chapter_overview import overview_preview
    from terminator.report_findings import capture, summarize

    chapter = SimpleNamespace(id="scope", title="账期核对")
    metrics = {"trend": {"latest": {"count": 30}, "total": 100, "zero": 0, "empty": None}}
    original = ("仅统计当月，以命中量为分母。累计 {trend.total}条、末月 {trend.latest.count}条，"
                "手写覆盖70%。真零 {trend::zero:pct}%，本期空 {trend.empty}%，错误字段 {trend.invalid}%。")
    preview = overview_preview(original, metrics.get)
    assert preview["source"] == original
    assert preview["text"] == ("仅统计当月，以命中量为分母。累计 100条、末月 30条，手写覆盖70%。"
                               "真零 0.00%，本期空 〔本期为空〕，错误字段 待核对。〔手写内容待核对〕")
    observed, checks = {}, {}
    with capture(observed, checks):
        out = render_chapter_overview(original, {"metric_results": metrics}, chapter=chapter)
    assert out == preview["text"]
    review = summarize(observed, checks)
    assert {(r["reference"], r["kind"]) for r in review["checks"]} == {
       ("invalid", "invalid_reference"), ("固定数字", "manual_review"),
       ("去重或分母口径", "manual_review"), ("统计期间", "manual_review")}
    assert all(row["sectionId"]=="scope" and row["block"]=="章节概要" for row in review["checks"])
    assert "手写覆盖70%" not in str(review) and "仅统计当月" not in str(review)
    pure = overview_preview("实际累计 {trend.total}条，末月 {trend.latest.count}条。", metrics.get)
    assert pure["issues"] == [] and pure["text"] == "实际累计 100条，末月 30条。"
