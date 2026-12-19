from types import SimpleNamespace

from terminator.config.profile import metric_requirements_from_profile
from terminator.render.table_section import TableNumbering, block_prose_preview, render_table_section
from terminator.report_findings import capture, summarize

INFO = {
    "volume": {"total": 100, "empty": None},
    "ranking": {"items": [{"key": "甲", "count": 40, "share_pct": 40}]},
    "matched": {"doc_count": 0},
}


def test_plain_and_caption_bindings_use_exact_metrics_and_keep_data_and_manual_checks_separate():
    blocks = [
        {"type": "text", "title": "定稿", "text": "全量 {volume::total}，引用 {ranking::invalid:pct}％"},
        {"type": "table", "title": "分组表", "metric": "ranking", "rows": "items",
         "columns": [{"key": "count", "label": "数量"}],
         "lead": "已选本期 {matched::doc_count:fixed2} 条",
         "note": "全量覆盖率70%；按订单号去重；榜首占 {ranking::items.0.share_pct:pct}%。参照 {figure_ref:分组图}",
         "tail": "保留合法空 {volume::empty}条"},
        {"type": "chart", "title": "分组图", "metric": "ranking", "rows": "items", "label": "key", "value": "count",
         "chart_type": "bar", "note": "参照 {table_ref:分组表}；无表 {table_no:未存在}"},
        {"type": "table", "title": "只进台账", "metric": "ranking", "ledger_only": True,
         "note": "不进入正文的 123.4%"},
    ]
    section = SimpleNamespace(id="s", title="按月")
    n = TableNumbering({"enabled": True})
    n.begin_chapter(2)
    config = {"sections": {"s": {"blocks": blocks}}, "_numbering": n}
    report = {"metric_results": INFO}
    checks = {}
    with capture({}, checks):
        n.collect_only = True
        render_table_section(report, {}, section, config)
        assert not checks
        n.collect_only = False
        n.rewind()
        out = render_table_section(report, {}, section, config)
    assert "全量 100，引用 〔字段待核对〕" in out and "〔字段待核对〕％" not in out
    assert "已选本期 0.00 条" in out and "保留合法空 〔本期为空〕" in out
    assert "榜首占 40.00%。参照 图 2-1〔手写内容待核对〕" in out
    assert "参照 表 2-1；无表 〔表号待核对：未存在〕" in out
    assert "不进入正文" not in out
    review = summarize({}, checks)["checks"]
    assert {(item["metric"], item["reference"], item["kind"]) for item in review} == {
        ("ranking", "invalid", "invalid_reference"),
        ("ranking", "固定数字", "manual_review"),
        ("ranking", "去重或分母口径", "manual_review"),
        ("ranking", "未存在", "invalid_reference"),
    }
    assert any(item["block"] == "第 2 块 · 分组表 · 表注" for item in review)
    assert any(item["block"] == "第 3 块 · 分组图 · 图注" for item in review)
    assert "全量覆盖率70%" not in str(review)

    preview = block_prose_preview(blocks[1], INFO["ranking"], INFO, {}, INFO.get,
                                  titles={("figure", "分组图"): 1}, numbering_enabled=True, fetched=True)
    assert preview["lead"]["text"] == "已选本期 0.00 条"
    assert "榜首占 40.00%。参照 〔正式生成时编号：分组图〕" in preview["note"]["text"]
    assert all(check["kind"] == "manual_review" for check in preview["note"]["issues"])


def test_structure_only_and_cross_source_dependencies_for_body_and_notes():
    table = {"type": "table", "note": "分组 {ranking::items.0.share_pct:pct}%"}
    report = {"report": {"chapters": [{"id": "chapter", "sections": [{"id": "s", "metrics": []}]}]},
              "metrics": {"metrics": [{"id": mid} for mid in ("volume", "ranking", "skipped")]},
              "render": {"content_templates": {"sections": {"s": {"blocks": [
                  {"type": "scope", "text": "全量 {volume::total} 条"},
                  {"type": "row", "blocks": [table]},
                  {"type": "table", "ledger_only": True, "note": "{skipped::total}"},
              ]}}}}}
    assert metric_requirements_from_profile(report).by_chapter["chapter"] == ("volume", "ranking")
    result = block_prose_preview(table, {}, {}, {}, {}.get, titles={}, numbering_enabled=False, fetched=False)
    assert result["note"]["text"] == "分组 〔待取数〕"
    assert not result["note"]["issues"]
