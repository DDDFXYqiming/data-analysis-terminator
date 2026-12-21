"""Synthetic checks for the literal text contract at the real import boundary."""
from contextlib import closing, contextmanager, nullcontext
import csv
import io
import json
import os
import time
from urllib.parse import quote, urlsplit
from uuid import uuid4
from zipfile import ZipFile

from elasticsearch import Elasticsearch
from openpyxl import Workbook, load_workbook
import pytest

from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile
from terminator.config.settings import get_settings
from terminator.data import dataset
from terminator.data.excel_adapter import ExcelAdapter
from terminator.data.excel_loader import ARCHIVE_PARTS, ConversionReport, load_excel_files
from tests.test_synthetic_inspection_857 import client_in

BASE = ("NA", "NULL", "null", "None", "N/A", "<NA>", None, "0", "001", "ok")
FOLLOWUP = ("NA", None)
ARCHIVE = (" NA ", "   ")


def file_bytes(suffix, headers, records):
    if suffix == "csv":
        out = io.StringIO(newline="")
        csv.writer(out).writerows([headers, *records])
        return out.getvalue().encode("utf-8-sig")
    out = io.BytesIO()
    book = Workbook()
    book.active.append(headers)
    for row in records:
        book.active.append(row)
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize("suffix", ["xlsx", "csv"])
def test_plain_typed_columns_and_aliases_do_not_change_other_columns(tmp_path, suffix):
    remarks = (*BASE, *ARCHIVE)
    # Only declared text gets protected. An unrelated legacy string column
    # still treats NA like the pandas fallback, and a declared number/date
    # continue to convert values and report an invalid input by field.
    src = tmp_path / f"single.{suffix}"
    headers = ("序号", "说明", "注释", "标签", "未声明", "量", "日期", "多个标签")
    types = {"id": "keyword", "remark": "keyword", "memo": "text", "tag": "string",
             "amount": "number", "day": "date", "labels": "string_list"}
    aliases = {"序号": "id", "说明": "remark", "注释": "memo", "标签": "tag", "量": "amount", "日期": "day", "多个标签": "labels"}
    src.write_bytes(file_bytes(suffix, headers, [
        (f"{i:03}", val, val, val, "NA" if i == 1 else "ordinary",
         "synthetic-bad-number" if i == 2 else "2.5", "synthetic-bad-date" if i == 2 else "2026-12-01",
         "NA" if i == 1 else "001, 0")
        for i, val in enumerate(remarks, 1)
    ]))
    report = ConversionReport()
    total, records = load_excel_files(src, aliases, types, report=report)
    rows = list(records)
    assert total == len(rows) == 12
    for col in ("remark", "memo", "tag"):
        assert [r[col] for r in rows] == list(remarks)
    assert rows[0]["id"] == "001" and rows[0]["未声明"] is None and rows[2]["未声明"] == "ordinary"
    assert [rows[0]["labels"], rows[1]["labels"]] == [[], ["001", "0"]]
    assert [rows[0]["amount"], rows[1]["amount"], rows[0]["day"], rows[1]["day"]] == [2.5, None, "2026-12-01", None]
    assert report.summary()["byField"] == {"amount": {"不是合法数字": 1}, "day": {"不是合法日期": 1}}
    assert "synthetic-bad" not in json.dumps(report.summary())
    config = dict(field_types=types, required_fields=list(types), field_aliases=aliases)
    assert ExcelAdapter({**config, "no_empty_fields": ["id"]}).validate_source(src).ok
    required_remark = ExcelAdapter({**config, "no_empty_fields": ["remark"]}).validate_source(src)
    # A required-nonblank column still forbids a real empty cell and a
    # whitespace-only cell; it never refuses a literal NA.
    assert len(required_remark.errors) == 1 and "2 个空单元格" in required_remark.errors[0]
    _, legacy = load_excel_files(src, {}, {})
    assert next(iter(legacy))["说明"] is None


@pytest.mark.parametrize("suffix", ["xlsx", "csv"])
def test_literal_protection_follows_the_explicit_alias_target(tmp_path, suffix):
    path = tmp_path/f"aliases.{suffix}"
    path.write_bytes(file_bytes(suffix, ("code", "amount"), [(None, "NA"), ("2.5", "001")]))
    aliases = {"code": "amount", "amount": "code"}
    types = {"amount": "number", "code": "keyword"}
    adapter = ExcelAdapter({"field_aliases": aliases, "field_types": types,
                            "required_fields": list(types), "no_empty_fields": ["code"]})
    assert adapter.validate_source(path).ok
    report = ConversionReport()
    _, rows = adapter.load(path, report=report)
    assert list(rows) == [{"amount": None, "code": "NA"}, {"amount": 2.5, "code": "001"}]
    assert not report.has_issues

    path.write_bytes(file_bytes(suffix, ("code", "amount"), [("2.5", None)]))
    check = adapter.validate_source(path)
    assert not check.ok and len(check.errors) == 1 and "字段「code」" in check.errors[0]
    assert "1 个空单元格" in check.errors[0]
    assert list(adapter.load(path)[1]) == [{"amount": 2.5, "code": None}]

    conflict = ExcelAdapter({"field_aliases": {"code": "code", "amount": "code"}, "field_types": types})
    check = conflict.validate_source(path)
    assert not check.ok and "映射后的列名重复" in check.errors[0]
    with pytest.raises(ValueError, match="映射后的列名重复"):
        list(conflict.load(path)[1])


def test_multi_file_and_existing_parts_share_literal_contract(tmp_path):
    aliases = {"传感器": "sensor", "备注": "remark"}
    types = {"sensor": "string", "remark": "keyword"}
    headers = tuple(aliases)
    for i, batch in enumerate((BASE, FOLLOWUP), 1):
        records = [(str(j), v) for j, v in enumerate(batch, 1)]
        (tmp_path/f"batch-{i}.xlsx").write_bytes(file_bytes("xlsx", headers, records))
        (tmp_path/f"part-{i}.csv").write_bytes(file_bytes("csv", headers, records))
    for glob in (None, ARCHIVE_PARTS):
        total, records = load_excel_files(tmp_path, aliases, types, input_glob=glob)
        assert total == 12
        assert [r["remark"] for r in records] == list(BASE + FOLLOWUP)


def config(engine, binding):
    typed = {"sensor": "keyword", "site": "keyword", "zone": "keyword", "remark": "keyword",
             "memo": "text", "tag": "string", "period": "keyword", "date": "date", "amount": "number"}
    data = {"engine": engine, "adapter": "field_pool" if engine == "duckdb" else "excel",
            "field_types": typed, "required_fields": list(typed), "identity_fields": ["sensor"],
            "no_empty_fields": ["sensor"], "date_field": "date", "month_field": "period", "timezone": "UTC",
            "field_aliases": {"传感器": "sensor", "站点": "site", "片区": "zone", "备注": "remark",
                              "说明": "memo", "标记": "tag", "业务期": "period", "日期": "date", "读数": "amount"},
            "dataset_id" if engine == "duckdb" else "es_index": binding}
    summary = "exact_diagnostic_summary"
    fields = ("all_rows", "eligible_rows", "excluded_rows", "groups", "involved_rows", "leave_one_excess")
    metric = {"id": "raw_repeat", "module": "duplicate_groups", "duplicate_exact_diagnostics": True,
              "record_field": "sensor", "province_field": "site", "grid_field": "zone", "content_field": "remark",
              "duplicate_month_field": "period", "duplicate_key": "province_grid_raw", "duplicate_window": "combined"}
    columns = [{"key": k, "label": k} for k in fields]
    return {"data": data, "metrics": {"metrics": [metric]},
            "report": {"title": "导入字面值合成验收", "chapters": [{"id": "case", "title": "精确分组",
                       "sections": [{"id": "summary", "title": "合成精确分组", "renderer": "table_section",
                                     "metrics": ["raw_repeat"]}]}],
                       "outputs": {"markdown": [{"key": "main", "filename": "literal.md"}]}},
            "render": {"content_templates": {"sections": {"summary": {"blocks": [
                {"type": "table", "metric": "raw_repeat", "rows": summary, "columns": columns},
            ]}}}, "ledgers": {"raw_repeat": {"metric": "raw_repeat", "sheets": [
                {"sheet_name": "精确分组", "rows": summary, "columns": columns},
            ]}}}}


def row_values(remarks, start=1):
    return [(f"{i:03}", "A", "01", value, value, value, "2026-12", "2026-12-01", 2.5)
            for i, value in enumerate(remarks, start)]


def imports(client, profile, parts, name, suffix, records):
    api = f"/api/profiles/{profile}/import"
    aliases = parts["data"]["field_aliases"]
    if suffix == "zip":
        out = io.BytesIO()
        with ZipFile(out, "w") as z:
            z.writestr("a.xlsx", file_bytes("xlsx", tuple(aliases), records[:1]))
            z.writestr("b.csv", file_bytes("csv", tuple(aliases.values()), records[1:]))
        body = out.getvalue()
    else:
        body = file_bytes(suffix, tuple(aliases), records)
    uploaded = {"file": (f"{name}.{suffix}", body)}
    h = client.post(f"{api}/headers", files=uploaded)
    assert h.status_code == 200, h.text
    preview = h.json()
    assert preview["mapping"]["ok"], preview
    assert not [p for p in preview["check"]["problems"] if p["severity"] == "blocking"]
    if name == "initial":
        fields = {m["target"]: m for m in preview["mapping"]["rows"]}
        assert fields["remark"]["source"] == "备注" and fields["remark"]["samples"] == ["NA", "NULL", "null"]
    if suffix == "zip":
        assert preview["archive"]["rows"] == len(records)
    spec = {"kind": "import", "profile": profile, "requestId": uuid4().hex,
            "recreate": False, "mapping": aliases,
            **{k: preview[k] for k in ("filename", "sha256", "revision")}}
    if suffix == "zip":
        spec["archiveToken"] = preview["archiveToken"]
    done = confirm(client, spec, files=None if suffix == "zip" else uploaded)
    assert done["status"] == "done", done
    receipt = done["result"]
    assert (receipt["success"], receipt["failed"], receipt.get("conversionIssues")) == (len(records), 0, None), receipt


def confirm(client, spec, *, files=None):
    reviewed = client.post("/api/operations/review", json=spec)
    assert reviewed.status_code == 200, reviewed.text
    ticket = reviewed.json()
    assert ticket["status"] == "review"
    response = client.post(f"/api/operations/{ticket['id']}/confirm",
                           data={"proof": ticket["proof"], "request": json.dumps(spec)}, files=files)
    assert response.status_code == 200, response.text
    return response.json()


def download(client, target, output):
    revision = client.get(f"/api/profiles/{target.name}").raise_for_status().json()["revision"]
    done = confirm(client, {"kind": "generate", "profile": target.name, "requestId": uuid4().hex,
                            "revision": revision})
    assert done["status"] in ("running", "done"), done
    job = done["result"]["jobId"]
    for _ in range(500):
        state = client.get(f"/api/reports/jobs/{job}").raise_for_status().json()
        if state["status"] not in ("queued", "running"):
            break
        time.sleep(.05)
    assert state["status"] == "done" and not state.get("mock"), state
    filename = next(i["name"] for i in state["outputs"] if i["name"].endswith(".xlsx"))
    data = client.get(f"/api/reports/jobs/{job}/files/{quote(filename)}").raise_for_status().content
    output.write_bytes(data)
    print(f"{target.name} formal job={job}; finished; downloaded 200")
    return list(load_workbook(io.BytesIO(data), data_only=True)["精确分组"].values)[-1]


@pytest.mark.parametrize("engine", ["duckdb", "elasticsearch"])
def test_actual_import_preview_append_and_formal_download(tmp_path, monkeypatch, engine):
    with (nullcontext() if engine == "duckdb" else isolated_es(monkeypatch)) as es:
        profile = "fixture876"
        target = tmp_path/"profiles"/profile
        target.mkdir(parents=True)
        binding = dataset.new_id() if engine == "duckdb" else "dat-test-876-" + uuid4().hex
        parts = config(engine, binding)
        write_profile(target, parts)

        def stored(remarks):
            if engine == "duckdb":
                snap = dataset.current(target, read_profile(str(target))["data"])
                indices = [list(snap.schema).index(k) for k in ("sensor", "remark", "memo", "tag")]
                with closing(dataset.connect(snap.path)) as db:
                    got = db.execute(f"SELECT {', '.join(f'c{i}' for i in indices)} FROM records ORDER BY c{indices[0]}").fetchall()
            else:
                fields = ("sensor", "remark", "memo", "tag")
                hits = es.search(index=binding, size=100, sort="sensor:asc",
                                 source=list(fields), query={"match_all": {}})["hits"]["hits"]
                got = [tuple(h["_source"].get(k) for k in fields) for h in hits]
            assert got == [(f"{i:03}", v, v, v) for i, v in enumerate(remarks, 1)]
            outcomes = [r[1] for r in got]
            assert outcomes.count(None) == remarks.count(None)
            print(f"{engine}: stored={len(got)}, true-null={outcomes.count(None)}, whitespace-only={outcomes.count('   ')}")

        try:
            with client_in(tmp_path, monkeypatch) as client:
                imports(client, profile, parts, "initial", "xlsx", row_values(BASE))
                stored(BASE)
                imports(client, profile, parts, "followup", "csv", row_values(FOLLOWUP, start=11))
                stored(BASE + FOLLOWUP)
                imports(client, profile, parts, "archive", "zip", row_values(ARCHIVE, start=13))
                stored(BASE + FOLLOWUP + ARCHIVE)
                assert download(client, target, tmp_path/"formal.xlsx") == (14, 11, 3, 1, 2, 1)
        finally:
            if engine == "elasticsearch":
                es.options(ignore_status=404).indices.delete(index=binding)


@contextmanager
def isolated_es(monkeypatch):
    url = os.environ.get("DAT_TEST_ES_876")
    if not url:
        pytest.skip("set DAT_TEST_ES_876 for a disposable dat-b-876-text loopback cluster")
    parsed = urlsplit(url)
    assert parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1") and parsed.port
    monkeypatch.setenv("ES_URL", url)
    monkeypatch.setenv("ES_USERNAME", "")
    monkeypatch.setenv("ES_PASSWORD", "")
    get_settings.cache_clear()
    try:
        with Elasticsearch(url) as es:
            assert es.info()["cluster_name"] == "dat-b-876-text"
            yield es
    finally:
        get_settings.cache_clear()
