"""Combinations of scoped workbook routes and explicit numbering protections."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from terminator.render.cross_ledger_route import validate_cross_ledger_layout, validate_number_reference_changes
from terminator.render.table_section import render_table_section
from terminator.render.xlsx_ledger import render_ledger


def fixture():
    a = {"type": "chart", "chart_type": "line", "title": "月趋势", "metric": "m", "rows": "rows",
         "label": "month", "value": "count", "chart_options": {"series_field": "area"}, "limit": 1, "unit": "件"}
    prose = {"type": "text", "text": "对照{figure_no:月趋势}；手写“月趋势”不要替换。"}
    report = {"chapters": [{"id": "c", "sections": [{"id": "a", "title": "趋势"}, {"id": "b", "title": "后文"}]}]}
    render = {"ledger_directory": True, "content_templates": {"sections":
        {"a": {"blocks": [a]}, "b": {"blocks": [prose]}}}}
    return report, render, a, prose


def test_chart_route_preserves_full_bound_source_and_rejects_new_dangling_refs(tmp_path):
    report, render, chart, prose = fixture()
    before = deepcopy(render)
    chart.update(delivery_mode="ledger", ledger_only=True, ledger_sheet="趋势原行")
    with pytest.raises(ValueError, match="后文.*月趋势.*趋势原行"):
        validate_cross_ledger_layout(report, render)
    with pytest.raises(ValueError, match="后文.*月趋势"):
        validate_number_reference_changes(report, before, report, render)
    prose["text"] = "见 Excel 工作表「趋势原行」；手写“月趋势”不要替换。"
    validate_cross_ledger_layout(report, render)
    validate_number_reference_changes(report, before, report, render)
    path = tmp_path / "chart.xlsx"
    receipt = []
    data = {"metric_results": {"m": {"rows": [
        {"month": "2026-03", "area": "001", "count": 0, "internal_payload": "not selected"},
        {"month": "2026-04", "area": "002", "count": None},
    ]}}}
    render_ledger(data, render, path, full_profile={"report": report}, receipt=receipt)
    book = load_workbook(path)
    assert list(book["趋势原行"].values) == [("month", "area", "count（件）"),
                                           ("2026-03", "001", 0), ("2026-04", "002", None)]
    assert book["目录"]["A2"].hyperlink.location == "'趋势原行'!A1"
    assert receipt[0]["returned"] == receipt[0]["written"] == 2
    assert receipt[0]["upstream"] == "unknown"
    assert "月趋势" not in render_table_section(data, {}, SimpleNamespace(id="a", title="趋势"),
                                             render["content_templates"])
    with pytest.raises(ValueError, match="没有图表所选"):
        render_ledger({"metric_results": {"m": {"items": [{"key": "other"}]}}}, render, path)


def test_guard_keeps_old_damage_legacy_numbering_scope_and_other_blocks():
    report, render, chart, prose = fixture()
    prose["text"] += "旧引用{table_no:从未存在}。"
    before = deepcopy(render)
    chart["title"] = "新名"
    with pytest.raises(ValueError, match="后文.*月趋势"):
        validate_number_reference_changes(report, before, report, render)
    prose["text"] = prose["text"].replace("{figure_no:月趋势}", "{figure_no:新名}")
    validate_number_reference_changes(report, before, report, render)
    chart.update(delivery_mode="both", ledger_only=False, ledger_sheet="共同")
    render["ledgers"] = {"other": {"sheets": [{"sheet_name": "共同"}]}}
    with pytest.raises(ValueError, match="重名"):
        validate_cross_ledger_layout(report, render)


def test_routed_row_members_do_not_leave_a_phantom_word_column():
    report, render, chart, _ = fixture()
    section = render["content_templates"]["sections"]["a"]
    chart.update(delivery_mode="ledger", ledger_only=True, ledger_sheet="趋势原行")
    section["blocks"] = [{"type": "row", "ratios": [2, 3], "blocks": [chart, {"type": "text", "text": "保留说明"}]}]
    configuration = {**render["content_templates"], "_output_target": "docx"}
    args = ({}, {}, SimpleNamespace(id="a", title="趋势"), configuration)
    body = render_table_section(*args)
    assert "保留说明" in body and "[并排开始]" not in body and "月趋势" not in body
    section["blocks"][0].update(delivery_mode="hidden", ledger_only=True)
    assert "保留说明" not in render_table_section(*args)
