from datetime import date, datetime, timezone

import pytest
from openpyxl import Workbook, load_workbook

from terminator.render.ledger_directory import SheetAudit
from terminator.render.ledger_rows import select_ledger_rows, write_excel_row
from terminator.render.xlsx_ledger import _write_rows, preview_sheet, render_ledger

COLUMNS = [{"key": "code", "label": "代码"}, {"key": "count", "label": "计数"}]
NAME = "全表核对"


def test_named_empty_and_missing_sources_do_not_implicitly_select_another_result():
    data = {
        "items": [{"code": "开头", "count": 1}], "named": [], "nested": {"point": []},
    }
    for source in ("named", "nested.point", "not_here"):
        chunk = select_ledger_rows(data, {"rows": source, "strict_row_source": True})
        assert chunk.source == source and chunk.available == 0 and chunk.rows == []
        audit = SheetAudit(NAME, "m")
        assert preview_sheet(data, {"rows": source, "strict_row_source": True, "columns": COLUMNS}, audit) == (
            ["代码", "计数"], [],
        )
        assert audit.source == source and audit.available == 0
        assert bool(audit.notes) == (source == "not_here")
    assert select_ledger_rows(data, {"rows": "named"}).rows == []
    # A never-resaved legacy miss is still recoverable, but records the true
    # selected source and the fact that it fell back, for the Excel directory.
    legacy = select_ledger_rows(data, {"rows": "old_key"})
    assert legacy.source == "items" and "既有回退" in legacy.notes[0] and len(legacy.rows) == 1


def test_all_rows_are_independent_of_preview_limit_and_declared_truncation():
    result = {"items": [{"code": f"{i:04}", "count": 1} for i in range(620)], "complete": True, "approximate": False}
    limited = select_ledger_rows(result, {"rows": "items"})
    full = select_ledger_rows(result, {"rows": "items", "limit_unbounded": True})
    assert (limited.available, len(limited.rows), len(full.rows)) == (620, 500, 620)
    assert "结果完整" in full.notice
    assert "未能证实" in select_ledger_rows({"items": []}, {"rows": "items", "limit_unbounded": True}).notice
    for warning in ({"complete": False}, {"truncated": True}, {"approximate": True}, {"status": "incomplete"}):
        with pytest.raises(ValueError, match="截断或近似"):
            select_ledger_rows({**result, **warning}, {"rows": "items", "limit_unbounded": True})
    with pytest.raises(ValueError, match="没有换用"):
        select_ledger_rows(result, {"rows": "unknown", "limit_unbounded": True})
    for limit in (0, -1, True, 100_000_000, "not_limit", 2.5):
        with pytest.raises(ValueError, match="前 N 行"):
            select_ledger_rows(result, {"rows": "items", "limit": limit})
    with pytest.raises(ValueError, match="控制字符"):
        write_excel_row(Workbook().active, 1, ["bad\x01value"])


def test_writing_a_range_does_not_scan_for_the_current_row(monkeypatch):
    sheet = Workbook().active

    def forbid_row_scan(_):
        raise AssertionError("workbook rows should be written directly at the supplied offsets")

    monkeypatch.setattr(type(sheet), "max_row", property(forbid_row_scan))
    assert _write_rows(sheet, ["代码"], [["001"]] * 10_000, None, "m", header_index=5) == 5
    assert sheet["A4"].value is None and sheet["A5"].value == "代码"
    assert sheet["A10005"].value == "001" and sheet["A10005"].data_type == "s"


def test_real_workbook_keeps_exact_literal_text_and_native_dates(tmp_path):
    columns = [{"key": k, "label": label} for k, label in [
        ("code", "代码"), ("literal", "含等号的文本"), ("error", "文本状态"), ("item", "编号"),
        ("day", "日期"), ("tz", "时间点"), ("actual", "数值"), ("blank", "空值"), ("flag", "是非"),
    ]]
    record = {"code": "001", "literal": "=1+1", "error": "#N/A", "item": 7812345678901234567,
              "day": date(2026, 3, 1), "tz": datetime(2026, 3, 1, 8, tzinfo=timezone.utc),
              "actual": 12.3, "blank": None, "flag": False}
    opts = {"ledger_directory": True, "ledgers": {"audit": {"metric": "m", "sheets": [
        {"sheet_name": NAME, "rows": "items", "columns": columns, "limit_unbounded": True},
        {"sheet_name": "仅表头", "rows": "empty", "columns": COLUMNS},
    ]}}}
    result = {"metric_results": {"m": {"items": [record], "empty": [], "complete": True, "approximate": False}}}
    output = render_ledger(result, opts, tmp_path / "literal.xlsx")
    wb = load_workbook(output, read_only=False, data_only=False)
    sheet = wb[NAME]
    assert [sheet.cell(2, c).data_type for c in (1, 2, 3, 4, 5, 6, 7, 9)] == ["s", "s", "s", "s", "d", "s", "n", "b"]
    assert [sheet.cell(2, c).value for c in range(1, 10)] == [
        "001", "=1+1", "#N/A", "7812345678901234567", datetime(2026, 3, 1), "2026-03-01T08:00:00+00:00",
        12.3, None, False,
    ]
    assert wb["目录"]["A2"].hyperlink.location == f"'{NAME}'!A1"
    assert wb["目录"]["G2"].value == 1 and wb["目录"]["H2"].value == 1
    assert list(wb["仅表头"].values) == [("代码", "计数")]
    assert wb["目录"]["G3"].value == 0 and wb["目录"]["H3"].value == 0
    assert load_workbook(output, data_only=True)[NAME]["B2"].value == "=1+1"


def fixture_parts():
    fields = ["code", "long_id", "literal", "text_date"]
    check = {"sheet_name": "O'Brien 核对表", "rows": "items", "columns": COLUMNS}
    literal_cols = [{"key": name, "label": title} for name, title in [
        ("code", "代码"), ("long_id", "原单编号"), ("literal", "人工记号"), ("text_date", "文本日期"), ("count", "笔数"),
    ]]
    return {
        "data": {"engine": "duckdb", "adapter": "field_pool", "dataset_id": "ds_" + "4" * 32,
                 "required_fields": fields, "field_types": dict.fromkeys(fields, "string")},
        "metrics": {"metrics": [{"id": "m", "module": "aggregate", "title": "本期源清单",
                                 "dimensions": [{"key": f, "field": f} for f in fields],
                                 "measures": [{"key": "count", "op": "count"}],
                                 "sort": [{"key": "code", "order": "asc"}]}]},
        "report": {"title": "真实表格范围合成验收", "heading_titles": "plain-v2", "chapters": [
            {"id": "c", "number": 1, "title": "当期总览", "sections": [
                {"id": "s", "title": "覆盖窗口", "renderer": "table_section", "metrics": ["m"]}]},
        ], "outputs": {k: [{"key": k, "filename": "scope." + ext}] for k, ext in (
            ("markdown", "md"), ("html", "html"), ("docx", "docx")
        )}},
        "render": {"ledger_directory": True, "ledger_filename": "scope.xlsx",
                   "ledgers": {"complete": {"metric": "m", "sheets": [
                       check, {"sheet_name": "字面文本", "rows": "items", "columns": literal_cols, "limit": 1},
                       {"sheet_name": "筛选后零行", "rows": "items", "columns": COLUMNS,
                        "row_filter": {"key": "count", "op": "gt", "value": 10}},
                       {"sheet_name": "未接结果", "rows": "not_here", "columns": COLUMNS, "strict_row_source": True},
                   ]}},
                   "content_templates": {"sections": {"s": {"blocks": [
                       {"type": "table", "title": "正式核对表", "rows": "items", "metric": "m",
                        "columns": COLUMNS, "limit": 3, "verify_with_ledger": check["sheet_name"]},
                   ]}}}},
    }
