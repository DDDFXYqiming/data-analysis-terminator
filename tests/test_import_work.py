import asyncio
import hashlib
import importlib
import io
import json
from decimal import Decimal

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from terminator.data import dataset, excel_loader
from terminator.data.field_pool import FieldPoolExcelAdapter


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
@pytest.mark.parametrize("pool", [True, False])
def test_single_file_counts_the_same_rows_it_converts(tmp_path, monkeypatch, suffix, pool):
    source = tmp_path / f"明细.{suffix}"
    frame = pd.DataFrame({"编号": ["001", "002", "003"], "value": ["1.00", "2.50", "0"]})
    if suffix == "csv":
        frame.to_csv(source, index=False)
    else:
        frame.to_excel(source, index=False)

    reads = []
    original = excel_loader.read_sheet

    def read(*args, **kwargs):
        if "nrows" not in kwargs:
            reads.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(excel_loader, "read_sheet", read)
    aliases = {"编号": "code", "value": "amount"}
    types = {"code": "keyword", "amount": "number"}
    if pool:
        adapter = FieldPoolExcelAdapter({"required_fields": list(types), "field_types": types,
                                         "engine": "duckdb", "field_aliases": aliases})
        count, rows = adapter.load(source)
    else:
        count, rows = excel_loader.load_excel_files(source, aliases, types)
    records = list(rows)
    assert reads == [source]
    assert count == len(records) == 3
    assert [row["code"] for row in records] == ["001", "002", "003"]
    assert [row["amount"] for row in records] == [1, Decimal("2.5"), 0]


def test_cached_conversions_still_report_invalid_line_and_keep_zone_local(tmp_path):
    source = tmp_path / "input.csv"
    source.write_text("day\n2026-10-01\n2026-10-01\n", encoding="utf8")
    data = {"required_fields": ["day"], "field_types": {"day": "datetime"}, "engine": "duckdb"}
    for zone, expected in [("+08:00", "2026-09-30T16:00:00.000Z"), ("UTC", "2026-10-01T00:00:00.000Z")]:
        count, rows = FieldPoolExcelAdapter({**data, "timezone": zone}).load(source)
        assert list(rows) == [{"day": expected}] * count
    source.write_text("day\n2026-10-01\n2026-10-01\ninvalid\n", encoding="utf8")
    _, rows = FieldPoolExcelAdapter(data).load(source)
    with pytest.raises(ValueError, match="第 4 行"):
        list(rows)


def test_local_append_rejects_late_duplicate_without_publishing_partial_batch(tmp_path):
    profile = tmp_path / "profiles" / "demo"
    profile.mkdir(parents=True)
    data = {"dataset_id": dataset.new_id(), "engine": "duckdb", "adapter": "field_pool",
            "required_fields": ["id", "text"], "field_types": {"id": "integer", "text": "keyword"},
            "identity_fields": ["id"]}
    source = tmp_path / "rows.csv"
    source.write_text("id,text\n0,原始\n", encoding="utf8")
    dataset.import_local(profile, data, source, replace=False)
    previous = dataset.current(profile, data)
    rows = "id,text\n" + "".join(f"{i},行{i}\n" for i in range(1, 4097))
    source.write_text(rows + "0,冲突\n", encoding="utf8")
    with pytest.raises(ValueError, match="行标识重复"):
        dataset.import_local(profile, data, source, replace=False, expected=1)
    assert dataset.current(profile, data) == previous
    assert list(previous.path.parent.glob("*.duckdb")) == [previous.path]
    source.write_text(rows + "4097,末行\n", encoding="utf8")
    dataset.import_local(profile, data, source, replace=False, expected=1)
    current = dataset.current(profile, data)
    assert (current.version, current.rows, current.imported) == (2, 4098, 4097)
    with dataset.connect(current.path) as db:
        assert db.execute("SELECT c1 FROM records WHERE c0 IN (0,4097) ORDER BY c0").fetchall() == [
            ("原始",), ("末行",),
        ]


def test_inspection_does_not_parse_spreadsheets_in_the_event_loop(monkeypatch):
    from terminator.api.app import app

    book = io.BytesIO()
    pd.DataFrame({"数量": range(25)}).to_excel(book, index=False)
    caller = pd.ExcelFile
    threads = []

    def open_book(source):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            threads.append("worker")
        else:
            threads.append("loop")
        return caller(source)

    monkeypatch.setattr(pd, "ExcelFile", open_book)
    client = TestClient(app)
    response = client.post("/api/data/inspect", files={"file": ("rows.xlsx", book.getvalue())})
    assert response.status_code == 200, response.text
    assert threads == ["worker"]
    assert response.json()["rowSampleCount"] == 20
    assert response.json()["fields"] == [{"name": "数量", "type": "number", "sample": ["0", "1", "2"]}]
    csv = client.post("/api/data/inspect", files={"file": ("rows.csv", "编号\n001\n".encode())})
    assert csv.json()["fields"][0]["sample"] == ["001"]


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
def test_preflight_counts_upload_in_place_and_keeps_digest(tmp_path, monkeypatch, suffix):
    api = importlib.import_module("terminator.api.app")
    profile = tmp_path / "profiles" / "demo"
    profile.mkdir(parents=True)
    data = {"dataset_id": dataset.new_id(), "engine": "duckdb", "adapter": "field_pool",
            "required_fields": ["code"], "field_types": {"code": "keyword"}}
    for name, value in (("data", data), ("metrics", {}), ("report", {"title": "Test"})):
        (profile / f"{name}.json").write_text(json.dumps(value), encoding="utf8")
    monkeypatch.setattr(api, "PROFILES_DIR", profile.parent)
    frame = pd.DataFrame({"code": ["001", "002", "003"]})
    buf = io.BytesIO()
    if suffix == "csv":
        frame.to_csv(buf, index=False)
    else:
        frame.to_excel(buf, index=False)
    raw = buf.getvalue()
    with TestClient(api.app) as client:
        response = client.post("/api/profiles/demo/import/headers", files={"file": (f"rows.{suffix}", raw)})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["rowCount"] == 3
    assert result["sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["headers"] == ["code"]
    assert not dataset.versions(profile, data)
