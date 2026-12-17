from types import SimpleNamespace

from terminator.render.table_section import render_table_section, scope_preview


def test_scope_preview_and_export_share_tokens():
    results = {"trend": {"month_count": 2}, "all": {"total": 4400}, "stats": {"rows": [{"amount": 0.3}]}}
    block = {"type": "scope", "text": "{month_count}个月、{sample_total_all}单、{rows.0.amount:share}", "metric": "stats"}
    config = {"scope_metrics": {"trend": "trend", "all": "all"}, "sections": {"s": {"blocks": [block]}}}
    preview = scope_preview(block, results["stats"], results, config)
    text = preview["text"]
    for key, value in preview["values"].items():
        text = text.replace(key, value)
    assert text == "2个月、4400单、30.00%"
    assert text in render_table_section({"metric_results": results}, {}, SimpleNamespace(id="s", title="核对"), config)
    assert scope_preview({}, {"scope": "仅本月"}, {}, {})["text"] == "仅本月"
