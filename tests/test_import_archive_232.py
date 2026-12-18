from __future__ import annotations

import csv
import importlib
import io
import json
import sqlite3
from contextlib import closing
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import openpyxl
import pytest
from fastapi.testclient import TestClient

from terminator.api import import_archive as az
from terminator.data import importer
from terminator.data.adapters import get_data_adapter

DATA = {
    "adapter": "excel",
    "es_index": "zip_test",
    "field_types": {"id": "keyword", "city": "keyword", "amount": "number"},
    "field_aliases": {"编号": "id", "城市": "city", "金额": "amount"},
    "required_fields": ["id", "city", "amount"],
}


def excel(*rows, title="明细"):
    book = openpyxl.Workbook()
    book.active.title = title
    for row in rows:
        book.active.append(row)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def pack(*pairs):
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as archive:
        for name, data in pairs:
            archive.writestr(name, data)
    buf.seek(0)
    return buf


def mixed():
    return pack(
        ("3/数据.XLSX", excel(["城市", "编号", "超出"], ["南市", "003", "不要"])),
        ("2.csv", "\ufeff金额,&#22478;&#24066;,编号\n3.5,西市,002\n"),
        ("1.xlsx", excel(["id", "city", "amount"], ["001", "北市", 2.5])),
        ("4.csv", "原始,其它\n1,2\n"),
        ("__MACOSX/a.xlsx", b"noise"),
        ("~$临时.xlsx", b"temp"),
        ("说明.txt", "说明"),
        ("空目录/", ""),
        ("坏表.xlsx", b"broken"),
    )


@pytest.mark.parametrize("adapter", ["excel", "field_pool"])
def test_real_adapters_preserve_alignment_missing_values_and_text_ids(tmp_path, monkeypatch, adapter):
    monkeypatch.setattr(az, "PART_ROWS", 1)
    data = {**DATA, "adapter": adapter}
    archive = az.read_archive(mixed(), data)
    with archive.stream:
        assert archive.headers == ["id", "city", "amount"]
        assert archive.samples == [["001", "北市", "2.5"]]
        meta = archive.summary
        assert [meta[k] for k in ("baseline", "entries", "tables", "full", "partial", "skipped", "rows")] == [
            "1.xlsx",
            9,
            5,
            2,
            1,
            6,
            3,
        ]
        assert meta["files"][2]["missing"] == ["amount"]
        assert meta["files"][2]["extra"] == ["超出"]
        options = archive.write_parts(tmp_path, data, None)
        assert len(list(tmp_path.glob("*.csv"))) == 3
        loader = get_data_adapter(adapter, {**data, **options})
        assert loader.validate_source(tmp_path).ok
        total, records = loader.load(tmp_path)
        assert total == 3
        assert list(records) == [
            {"id": "001", "city": "北市", "amount": 2.5},
            {"id": "002", "city": "西市", "amount": 3.5},
            {"id": "003", "city": "南市", "amount": None},
        ]


def test_keyed_archive_distinguishes_missing_selected_column_from_explicit_blank(tmp_path):
    archive = az.read_archive(mixed(), DATA)
    try:
        with pytest.raises(ValueError, match="3/数据.XLSX.*缺少合并所选列.*amount.*本批未写入"):
            archive.write_parts(tmp_path, DATA, None, exact_selected=True)
        assert not list(tmp_path.iterdir())
    finally:
        archive.close()

    headers = ["id", "city", "amount"]
    archive = az.read_archive(pack(("1.xlsx", excel(headers, ["001", "北市", None]))), DATA)
    try:
        options = archive.write_parts(tmp_path, DATA, None, direct=True, exact_selected=True)
        _, records = get_data_adapter("excel", {**DATA, **options}).load(tmp_path)
        assert list(records) == [{"id": "001", "city": "北市", "amount": None}]
    finally:
        archive.close()


def test_unreadable_or_ambiguous_member_does_not_leak_earlier_rows(tmp_path):
    archive = az.read_archive(
        pack(
            ("00.csv", "id,编号\n1,2\n"),
            ("01.csv", "id,city,amount\n1,北市,7\n"),
            ("02.csv", 'id,city,amount\n2,东市,13\n"bad'),
            ("03.csv", "id,city,amount\n4,多列,9,没有表头\n"),
            ("04.csv", "id,city,amount\n"),
            ("05.csv", b"id,city,amount\n\xff\n"),
            ("06.csv", "id,city,amount\n3,南市,9\n"),
        ),
        DATA,
    )
    with archive.stream:
        assert archive.summary["baseline"] == "01.csv"
        assert archive.summary["skipped"] == 5
        archive.write_parts(tmp_path, DATA, None)
        with next(tmp_path.glob("*.csv")).open(encoding="utf-8", newline="") as output:
            assert list(csv.reader(output)) == [
                ["id", "city", "amount"],
                ["1", "北市", "7"],
                ["3", "南市", "9"],
            ]


@pytest.mark.parametrize("kind", ["none", "empty", "headers", "malformed", "encrypted"])
def test_no_usable_tables_or_invalid_zip(kind, monkeypatch):
    source = {
        "none": pack(("readme.txt", "hi")),
        "empty": pack(("empty.xlsx", excel())),
        "headers": pack(("a.csv", "a,b\n")),
        "malformed": io.BytesIO(b"this is not ZIP"),
        "encrypted": pack(("a.csv", "id\n1\n")),
    }[kind]
    if kind == "encrypted":
        original = ZipFile.infolist

        def encrypted(self):
            infos = original(self)
            infos[0].flag_bits |= 1
            return infos

        monkeypatch.setattr(ZipFile, "infolist", encrypted)
    with pytest.raises(ValueError, match="没有可合并|损坏|已加密"):
        az.read_archive(source, DATA)


def test_reject_unsafe_entries_without_writing_member_paths(tmp_path):
    outside = tmp_path / "outside.csv"
    link = ZipInfo("link.csv")
    link.external_attr = 0o120777 << 16
    archive = az.read_archive(
        pack(
            ("../outside.csv", "id\nbad\n"),
            ("/tmp/other.csv", "id\nbad\n"),
            ("..\\win.csv", "id\nbad\n"),
            (link, "id\nbad\n"),
            ("folder/a.csv", "id\nok\n"),
        ),
        DATA,
    )
    with archive.stream:
        assert archive.summary["skipped"] == 4
        assert archive.samples == [["ok"]]
        assert not outside.exists()


@pytest.mark.parametrize("limit", ["MAX_ENTRIES", "EXPANDED_MIB", "MAX_OUTPUT"])
def test_archive_limits_apply_before_import(limit, monkeypatch):
    monkeypatch.setattr(az, limit, 0)
    with pytest.raises(az.ArchiveLimit):
        az.read_archive(mixed(), DATA)


def test_nested_excel_budget_blocks_whole_archive(monkeypatch):
    real_budget = az._Budget
    monkeypatch.setattr(az, "_Budget", lambda: real_budget(remaining=1))
    with pytest.raises(az.ArchiveLimit, match="XLSX 内部"):
        az.read_archive(mixed(), DATA)


def test_manual_mapping_drops_ignored_named_column_and_preserves_values(tmp_path):
    data = {**DATA, "required_fields": ["id", "city"]}
    archive = az.read_archive(pack(("1.csv", "编号,city,amount\n001,&#22478;,3\n")), data)
    with archive.stream:
        archive.write_parts(tmp_path, data, {"编号": "id", "city": "city", "amount": ""})
        text = next(tmp_path.glob("*.csv")).read_text()
        assert text == "id,city\n001,&#22478;\n"


def test_no_empty_contract_holds_for_later_files(tmp_path):
    archive = az.read_archive(mixed(), DATA)
    with archive.stream, pytest.raises(ValueError, match="不允许为空"):
        archive.write_parts(tmp_path, {**DATA, "no_empty_fields": ["amount"]}, None)


def test_ticket_is_scoped_single_use_and_discard_closes_stream():
    store = az.ArchiveStore()
    first = az.read_archive(mixed(), DATA)
    key = ("profile", "revision", "file", "hash")
    token = store.save(key, first)
    with pytest.raises(ValueError, match="失效"):
        store.get(token, ("other", *key[1:]), take=True)
    assert store.get(token, key, take=True) is first
    with first.stream, pytest.raises(ValueError, match="失效"):
        store.get(token, key, take=True)
    second = az.read_archive(mixed(), DATA)
    store.discard(store.save(key, second))
    assert second.stream.closed


@pytest.fixture
def api(tmp_path, monkeypatch):
    app = importlib.import_module("terminator.api.app")
    target = tmp_path / "profiles" / "zip_test"
    target.mkdir(parents=True)
    for name, value in [
        ("data", DATA),
        ("report", {"title": "合并测试", "chapters": []}),
        ("metrics", {"metrics": []}),
    ]:
        (target / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(app, "PROFILES_DIR", target.parent)
    monkeypatch.setattr(app.modules, "es_reachable", lambda *_: True)
    writes = []

    def capture(self, source, *, recreate_index, profile_path, overrides):
        adapter = get_data_adapter("excel", {**DATA, **overrides})
        total, rows = adapter.load(source)
        writes.append((list(rows), recreate_index))
        return {"index": "zip_test", "total": total, "success": total, "failed": 0}

    monkeypatch.setattr("terminator.agent_core.TerminatorAgent.import_data", capture)
    client = TestClient(app.create_app())
    yield client, writes, target
    client.close()


def preview(client):
    response = client.post("/api/profiles/zip_test/import/headers", files={"file": ("batch.zip", mixed())})
    assert response.status_code == 200, response.text
    doc = response.json()
    assert doc["check"]["format"]["supported"]
    assert doc["archive"]["rows"] == 3
    return {
        "kind": "import",
        "profile": "zip_test",
        "requestId": uuid4().hex,
        "recreate": True,
        "mapping": {k: k for k in doc["headers"]},
        **{k: doc[k] for k in ["revision", "sha256", "archiveToken", "filename"]},
    }


def test_confirm_uses_reviewed_archive_once_and_receipt_omits_file_list(api, tmp_path):
    client, writes, _ = api
    spec = preview(client)
    review = client.post("/api/operations/review", json=spec).json()
    assert not writes
    assert any("部分对齐 1" in line for line in review["impact"])
    url = f"/api/operations/{review['id']}/confirm"
    form = {"proof": review["proof"], "request": json.dumps(spec)}
    response = client.post(url, data=form)
    assert response.status_code == 200, response.text
    assert response.json()["result"]["archive"]["files"][2]["extra"] == ["超出"]
    assert client.post(url, data=form).json()["status"] == "done"
    assert len(writes) == 1 and writes[0][1] and writes[0][0][1]["city"] == "西市"
    with closing(sqlite3.connect(tmp_path / "data/operation-receipts.sqlite3")) as db:
        row = db.execute("select result from actions").fetchone()
        assert "archive" not in row[0] and "files" not in row[0]
    assert client.post("/api/operations/review", json={**spec, "requestId": uuid4().hex}).status_code == 400


@pytest.mark.parametrize(
    "change", ["sha256", "mapping", "filename", "missing", "discard", "revision", "second_file"]
)
def test_confirm_requires_the_same_archive_and_profile(api, change):
    client, writes, target = api
    spec = preview(client)
    ticket = client.post("/api/operations/review", json=spec).json()
    if change == "discard":
        client.post("/api/operations/discard-archive", data={"token": spec["archiveToken"]})
    if change == "revision":
        (target / "report.json").write_text('{"title":"changed","chapters":[]}')
    edit = {
        "sha256": {"sha256": "0" * 64},
        "mapping": {"mapping": {"id": "id"}},
        "filename": {"filename": "other.zip"},
        "missing": {"archiveToken": None},
    }.get(change, {})
    response = client.post(
        f"/api/operations/{ticket['id']}/confirm",
        data={"proof": ticket["proof"], "request": json.dumps({**spec, **edit})},
        files={"file": ("batch.zip", mixed())} if change == "second_file" else None,
    )
    assert response.status_code in (400, 409)
    assert not writes
    client.post("/api/operations/discard-archive", data={"token": spec["archiveToken"]})


def test_direct_import_api_keeps_summary_and_uses_same_alignment(api):
    client, writes, _ = api
    files = {"file": ("batch.zip", mixed())}
    denied = client.post("/api/profiles/zip_test/import", files=files)
    assert denied.status_code == 400 and "未配置记录标识" in denied.json()["detail"]
    assert not writes
    response = client.post("/api/profiles/zip_test/import", params={"append_by_content": True}, files=files)
    assert response.status_code == 200, response.text
    assert response.json()["archive"]["rows"] == 3
    assert writes[0][0][2] == {"id": "003", "city": "南市", "amount": None}


def test_explicit_zip_key_updates_but_missing_keys_and_single_files_keep_multiplicity(monkeypatch):
    calls = []

    def fake_bulk(_es, actions, **kwargs):
        calls.extend(a["_id"] for a in actions)
        return len(calls), []

    monkeypatch.setattr(importer, "bulk", fake_bulk)
    rows = [{"id": "1", "n": 1}, {"id": "1", "n": 2}, {"id": None}, {"id": None}]
    batch = {"updated": 0}
    importer._bulk_import_chunk(None, "test", rows, identity=["id"], batch=batch)
    assert calls[0] == calls[1] and calls[2] != calls[3] and batch["updated"] == 1
    calls.clear()
    importer._bulk_import_chunk(None, "test", rows, identity=["id"])
    assert len(set(calls)) == 4


def test_intermediate_csv_preserves_text_and_numeric_keys_across_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(az, "PART_ROWS", 2)
    data = {**DATA, "field_types": {"id": "integer", "city": "keyword", "amount": "number"}}
    archive = az.read_archive(
        pack(
            ("1.csv", "id,city,amount\n7,NA,2\n,NULL,3\n"),
            ("2.csv", "amount,id,city\n4,7,新市\n"),
        ),
        data,
    )
    with archive.stream:
        overrides = archive.write_parts(tmp_path, data, None)
        loader = get_data_adapter("excel", {**data, **overrides})
        total, items = loader.load(tmp_path)
        rows = list(items)
        assert total == len(rows) == 3
        assert [r["city"] for r in rows] == ["NA", "NULL", "新市"]
        assert rows[1]["id"] is None
        assert importer._build_doc_id(rows[0], ["id"]) == importer._build_doc_id(rows[2], ["id"])


def test_duplicate_archive_table_paths_are_rejected():
    with pytest.raises(ValueError, match="重复的表格路径"):
        az.read_archive(pack(("a/01.csv", "id\n1\n"), ("a\\01.csv", "id\n2\n")), DATA)


def test_scan_discards_entire_batch_on_temporary_storage_failure(monkeypatch):
    def no_space(*args, **kwargs):
        raise OSError("no space")

    monkeypatch.setattr(az, "_add_table", no_space)
    with pytest.raises(OSError, match="no space"):
        az.read_archive(mixed(), DATA)


def test_archive_to_word_in_unicode_path(tmp_path):
    from docx import Document

    from terminator.render.blocks import Paragraph
    from terminator.render.docx_style import DocxConfig, build_document, render_blocks

    folder = tmp_path / "门店 汇总"
    folder.mkdir()
    source = folder / "一季度 数据.zip"
    source.write_bytes(mixed().getvalue())
    with source.open("rb") as stream:
        archive = az.read_archive(stream, DATA)
        with archive.stream:
            options = archive.write_parts(folder, DATA, None)
            _, records = get_data_adapter("excel", {**DATA, **options}).load(folder)
            cities = [row["city"] for row in records]
    source.unlink()
    cfg = DocxConfig()
    doc = build_document(cfg)
    render_blocks(doc, [Paragraph(text="、".join(cities))], cfg)
    draft = folder / "草稿.docx"
    doc.save(draft)
    report = draft.rename(folder / "城市 报告.docx")
    assert any("北市、西市、南市" in p.text for p in Document(report).paragraphs)
    report.unlink()


def test_parallel_preserves_order_aliases_skips_and_limits(tmp_path, monkeypatch):
    content = [
        ("3.xlsx", excel(["city", "编号", "金额"], ["乙", "002", 3])),
        ("2.xlsx", excel(["编号", "城市", "金额"], ["999", "跳过", 4], [1, 2, 3, 4])),
        ("1.xlsx", excel(["编号", "城市", "金额"], ["001", "甲", 2])),
        ("4.csv", "编号,城市,金额\n003,丙,5\n"),
    ]
    data = {**DATA, "adapter": "field_pool"}
    expected = az.read_archive(pack(*content), data)
    monkeypatch.setattr(az, "_PARALLEL_BYTES", 0)
    monkeypatch.setattr(az, "_WORKERS", 2)
    actual = az.read_archive(pack(*content), data)
    with actual.stream, expected.stream:
        assert actual.summary == expected.summary
        assert actual.summary["rows"] == 3
        assert actual.summary["skipped"] == 1
        part = expected.write_parts(tmp_path, data, None)
        direct = actual.write_parts(tmp_path, data, None, direct=True)
        assert "_reviewed_rows" in direct
        for options in (part, direct):
            source = get_data_adapter("field_pool", {**data, **options})
            assert source.validate_source(tmp_path).ok
            total, rows = source.load(tmp_path)
            assert total == 3
            assert [(r["id"], r["city"], r["amount"]) for r in rows] == [
                ("001", "甲", 2), ("002", "乙", 3), ("003", "丙", 5)
            ]


def test_reviewed_stream_cannot_skip_selected_column_validation(tmp_path):
    data = {**DATA, "adapter": "field_pool"}
    archive = az.read_archive(pack(("x.csv", "id,city,amount\n001,甲,\n")), data)
    with archive.stream, pytest.raises(ValueError, match="不允许为空"):
        archive.write_parts(tmp_path, {**data, "no_empty_fields": ["amount"]}, None, direct=True)


def test_parallel_bulk_counts_all_failures_and_preserves_duplicate_ids(monkeypatch):
    actions = []

    def write(es, records, **options):
        assert options["thread_count"] == 2 and options["queue_size"] == 2
        for record in records:
            actions.append(record["_id"])
            yield len(actions) <= 2, {"index": {"status": 400, "error": {"type": "bad_value"}}}

    monkeypatch.setattr(importer, "parallel_bulk", write)
    rows = [{"city": "甲"}] * 11
    assert importer._bulk_import_chunk(None, "test", rows, parallel=True) == (2, 9)
    assert len(set(actions)) == len(rows)
    assert actions[1] == actions[0] + "#dup1"


def test_conflicting_archive_rows_never_start_es_writes(monkeypatch, tmp_path):
    from types import SimpleNamespace

    total = 50000
    adapter = SimpleNamespace(
        validate_source=lambda path: SimpleNamespace(ok=True),
        load=lambda path: (total, ({"id": "1", "n": n} for n in range(total))),
    )
    monkeypatch.setattr(importer, "get_data_adapter", lambda *a, **kw: adapter)
    monkeypatch.setattr("terminator.data.es_client.ensure_index", lambda *a, **kw: None)
    def unexpected(**kwargs):
        raise AssertionError("a conflicting source must stop before touching the index")
    client = SimpleNamespace(indices=SimpleNamespace(
        get_mapping=lambda **kw: {"test":{"mappings":{"properties":{"id":{"type":"keyword"}}}}},
        refresh=unexpected,
    ))
    with pytest.raises(ValueError, match="本批同一记录标识出现不同内容"):
        importer.import_excel_to_es(client, "test", tmp_path, profile={"_archive_batch": True, "identity_fields": ["id"]})


def test_business_zip_limits_are_layered(tmp_path):
    from fastapi import HTTPException, UploadFile

    from terminator.api.app import _check_import_file

    with (tmp_path / "sized").open("w+b") as stream:
        stream.truncate(388 * 1024**2)
        assert _check_import_file(UploadFile(file=stream, filename="batch.zip"))[1] == "batch.zip"
        with pytest.raises(HTTPException):
            _check_import_file(UploadFile(file=stream, filename="sheet.xlsx"))
        stream.truncate(az.UPLOAD_MIB * 1024**2 + 1)
        with pytest.raises(HTTPException):
            _check_import_file(UploadFile(file=stream, filename="oversize.zip"))


def test_sheet_allowance_is_not_inherited_by_other_zip_entries(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    book = MagicMock()
    monkeypatch.setattr(az, "ZipFile", lambda stream: book)
    sheet = SimpleNamespace(filename="xl/worksheets/sheet1.xml", file_size=600 * 1024**2)
    book.__enter__.return_value.infolist.return_value = [sheet]
    budget = az._Budget()
    for _ in range(13):
        budget.check_excel(io.BytesIO())
    with pytest.raises(az.ArchiveLimit):
        budget.check_excel(io.BytesIO())
    for name in ["xl/sharedStrings.xml", "xl/worksheets/sheet1.xml.tmp", "xl/worksheets/../sheet1.xml"]:
        sheet.filename = name
        with pytest.raises(az.ArchiveLimit):
            az._Budget().check_excel(io.BytesIO())
    sheet.filename = "xl/worksheets/sheet2.xml"
    sheet.file_size = az.MAX_SHEET + 1
    with pytest.raises(az.ArchiveLimit):
        az._Budget().check_excel(io.BytesIO())


def test_slow_first_workbook_does_not_idle_other_workers_or_reorder_rows(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    monkeypatch.setattr(az, "_PARALLEL_BYTES", 0)
    monkeypatch.setattr(az, "_WORKERS", 2)
    monkeypatch.setattr(az, "ProcessPoolExecutor", lambda max_workers, **kw: ThreadPoolExecutor(max_workers))
    original = az._decode
    later_ready = Event()

    def decode(path, *args):
        if path.stem == "1":
            assert later_ready.wait(5)
        answer = original(path, *args)
        if path.stem == "3":
            later_ready.set()
        return answer

    monkeypatch.setattr(az, "_decode", decode)
    source = pack(*[(f"{i}.xlsx", excel(["id", "city", "amount"], [str(i), "甲", i])) for i in range(7)])
    archive = az.read_archive(source, DATA)
    with archive.stream:
        archive.stream.seek(0)
        assert [r[0] for r in csv.reader(archive.stream)] == list("0123456")
        assert archive.summary["full"] == 7
