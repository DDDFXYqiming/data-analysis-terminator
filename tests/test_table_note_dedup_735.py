from types import SimpleNamespace

import pytest

from terminator.render.table_section import render_table_section, repeated_table_note
from terminator.report_findings import capture, summarize


def _render(note, target="markdown"):
    checks = {}
    block = {"type": "table", "metric": "m", "title": "按月核对", "rows": "items",
             "columns": [{"key": "label"}], "source_note": "脱敏月报", "note": note}
    data = {"metric_results": {"m": {"items": [{"label": "甲"}], "filter_summary": "已去重"}}}
    profile = {"sections": {"s": {"blocks": [block]}}, "_output_target": target}
    with capture({}, checks):
        output = render_table_section(data, {}, SimpleNamespace(id="s", title="口径"), profile)
    return output, block, (summarize({}, checks) or {}).get("checks", [])


@pytest.mark.parametrize("target", ["markdown", "html", "docx"])
def test_exact_duplicate_is_displayed_once_but_manual_audit_and_configuration_remain(target):
    source = " 注 :  筛选口径: 已去重。  "
    rendered, block, checks = _render(source, target)
    assert rendered.count("已去重") == 1
    assert "筛选口径：已去重" in rendered
    assert block["note"] == source
    assert any(row["reference"] == "去重或分母口径" for row in checks)


def test_other_phrasings_and_added_facts_are_not_silently_removed():
    for source, content in [
        ("筛选口径：已去重。另见附表", "另见附表"),
        ("筛选口径：未去重", "未去重"),
        ("筛选口径：{m::total}", "字段待核对"),
    ]:
        rendered, block, _ = _render(source)
        assert "筛选口径：已去重" in rendered and content in rendered
        assert block["note"] == source
    assert repeated_table_note("来源 : 脱敏月报 · 筛选口径：已去重.", ["来源：脱敏月报", "筛选口径：已去重"])
    assert not repeated_table_note("已去重", ["筛选口径：已去重"])
