import csv
import io
import json
from contextlib import closing
from datetime import datetime

import openpyxl
import pytest

from terminator.data import bulk_pipeline, plain_sheet
from terminator.data.derived_fields import DerivedFields
from terminator.data.excel_loader import ConversionReport, load_excel_files
from terminator.data.field_pool import ReviewedRows
from terminator.data.importer import _build_doc_id


def test_parallel_conversion_matches_order_ids_and_bad_rows(tmp_path):
    raw = io.StringIO(newline="")
    writer = csv.writer(raw)
    for i in range(20003):
        writer.writerow(["0001", '引号"和换行\r\n第二行', "坏日期" if i in (1, 9999, 10000, 20000) else "2026-02-11",
                         "坏数" if i in (10001, 20001) else str(i)])
    fields = {"code": "keyword", "text": "text", "day": "date", "value": "number"}
    derived = DerivedFields({"required_fields": list(fields), "derived_fields": {
        "month": {"op": "date", "source": "day", "format": "%Y-%m"},
        "instant": {"op": "date", "source": "day"},
    }})

    def load(report):
        return load_excel_files(tmp_path, {}, fields, report=report,
                                reviewed_rows=ReviewedRows(raw, list(fields), 20003))[1]

    expected = ConversionReport()
    original = [derived.apply(item) for item in load(expected)]
    actual = ConversionReport()
    output = list(bulk_pipeline.encoded_rows(load(actual), derived))
    assert [json.loads(body) for _, body in output] == original
    assert [key.hex() for key, _ in output] == [_build_doc_id(row) for row in original]
    assert expected.summary() == actual.summary()
    assert actual.summary()["total"] == 6
    assert original[0]["instant"] == "2026-02-11 00:00:00"


@pytest.mark.parametrize("last", [False, True])
def test_fast_sheet_decodes_xml_and_falls_back_without_replaying_rows(last):
    source = io.BytesIO()
    book = openpyxl.Workbook()
    book.active.append(["a", "b", "c"])
    book.active.append([" 007 ", "a\tb\n甲&乙 <尾>", '"one"'])
    book.active.append(["", "保留", None])
    if last:
        book.active.append([datetime(2026, 1, 31), 3.5, True])
    book.save(source)
    with closing(openpyxl.load_workbook(source, read_only=True, data_only=True)) as read:
        sheet = read.active
        sheet.reset_dimensions()
        def normalized(rows):
            return [[v if v is not None else "" for v in row] for row in rows]
        assert normalized(plain_sheet.worksheet_values(sheet)) == normalized(sheet.values)


@pytest.mark.parametrize("day", [
    "20261001", "20240229", "20260229", "20261231120059", "20261231235960",
    "20260922134501.0", "2026-02-16T23:12:31", None, "not a date",
])
def test_compact_times_match_existing_date_rules(day):
    from terminator.data.derived_fields import _date

    s = str(day or "").strip().removesuffix(".0").replace("T", " ", 1)
    try:
        expected = (datetime.strptime(s, "%Y%m%d" if len(s) == 8 else "%Y%m%d%H%M%S")
                    if s.isdigit() and len(s) in (8, 14) else datetime.fromisoformat(s[:19]))
    except ValueError:
        expected = None
    assert _date(day) == expected


def test_plain_cells_preserve_boundaries():
    xml = b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
    xml += b'<row r="1"><c r="A1" t="inlineStr" /><c r="B1" t="inlineStr"><is><t>a&#9;b</t></is></c></row>'
    xml += b'<row r="2"><c r="A2" t="inlineStr"><is><t>&#127;&amp;</t></is></c><c r="B2" t="inlineStr"/></row>'
    xml += b'</sheetData></worksheet>'
    assert list(plain_sheet._inline_rows(io.BytesIO(xml))) == [["", "a\tb"], ["\x7f&", ""]]


def test_writer_rejects_incomplete_receipts():
    class Client:
        def bulk(self, **kw):
            return {"items": [], "took": 3}

    rows = [{"_id": "123", "_index": "test", "_source": b"{}"}]
    with pytest.raises(RuntimeError, match="响应数量"):
        list(bulk_pipeline.parallel_bulk(Client(), rows, chunk_size=1, max_chunk_bytes=1024,
                                         thread_count=1, queue_size=1))


def test_tabular_text_and_numeric_fast_path_keeps_leading_zeros_and_nulls(tmp_path):
    fields = {"reference": "keyword", "text": "string", "amount": "number"}
    stream = io.StringIO("00001,NA,2.75\r\n00002,,\r\n003,null,wrong\r\n")
    report = ConversionReport()
    total, rows = load_excel_files(tmp_path, {}, fields, report=report,
                                   reviewed_rows=ReviewedRows(stream, list(fields), 3))
    assert total == 3
    assert list(rows) == [
        {"reference": "00001", "text": "NA", "amount": 2.75},
        {"reference": "00002", "text": None, "amount": None},
        {"reference": "003", "text": "null", "amount": None},
    ]
    assert report.summary()["examples"][0]["row"] == 4


def test_transport_splits_by_count_and_bytes_and_preserves_status():
    rows = [{"_id": str(i), "_index": "items", "_source": b'{"key":"1"}'} for i in range(5)]
    batches = list(bulk_pipeline._chunks(rows, chunk_size=2, max_chunk_bytes=10000))
    assert [size for _, size, _ in batches] == [2, 2, 1]
    assert [size for _, size, _ in bulk_pipeline._chunks(rows, 100, 50)] == [1] * 5
    assert [json.loads(line)["index"]["_id"] for _, _, payload in batches
            for line in payload.splitlines()[::2]] == [str(i) for i in range(5)]
