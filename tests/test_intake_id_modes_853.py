from __future__ import annotations

from decimal import Decimal
import io
import json
import os
import time
from urllib.parse import urlsplit
from uuid import uuid4

import duckdb
import pytest

from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone import duplicate_intake as intake
from terminator.analysis.metrics.standalone.duplicate_groups import Module
from terminator.config.schema import MetricDefinition

FIELDS = {"period": "keyword", "branch": "keyword", "loan": "keyword", "message": "text", "at": "datetime"}
PARAMS = {intake.MODE: True, intake.MONTH: "period", "province_field": "branch",
          "record_field": "loan", "content_field": "message"}
SUMMARY, MONTH, GROUP = "intake_summary_rows", "intake_month_rows", intake.GROUP_RESULT
FLOAT = Decimal("1.12345678901234567890123456789")
UNSAFE = 9007199254740993
FIXTURE = [
    ("2026-01", "east-private", "001"), ("2026-01", "east-private", "1"),
    ("2026-01", "east-private", 1), ("2026-01", "east-private", True),
    ("2026-01", "west-private", "001"), ("2026-01", "west-private", None),
    ("2026-02", "east-private", 1), ("2026-02", "east-private", FLOAT),
    ("2026-02", "east-private", UNSAFE), ("2026-02", "west-private", "1"),
    ("2026-03", "east-private", "out-of-period-sentinel"),
]
CHECK = ("observed_rows", "valid_id_rows", "missing_id_rows", "invalid_id_rows",
         "id_converted_integer_rows", "id_integer_disabled_rows", "id_unsafe_integer_rows",
         "id_float_rows", "id_boolean_rows")
OUT = (*CHECK, "global_distinct_ids", "global_id_excess", "scan_state", "id_coverage_state")
BY_MONTH = ("month", *CHECK, "distinct_ids", "month_id_excess", "scan_state", "id_coverage_state")
BY_GROUP = ("month", "group_id", *CHECK, "distinct_ids", "id_excess", "scan_state", "id_coverage_state")


def source(doc):
    period, branch, value = doc
    return {"period": period, "branch": branch, "loan": float(value) if isinstance(value, Decimal) else value,
            "message": "Private synthetic body", "at": period + "-05T12:00:00Z"}


def sql_oracle(mode):
    # Independent typed SQL: never coerce a mixed JSON column silently to text.
    rows = []
    for p, region, v in FIXTURE:
        typ = {bool:"boolean", int:"integer", str:"text", Decimal:"float", type(None):"null"}[type(v)]
        rows.append((p, region, typ, v if typ == "text" else None, v if typ == "integer" else None))
    with duckdb.connect(":memory:",config={"threads": 1}) as db:
        db.execute("CREATE TABLE base(m VARCHAR, branch VARCHAR, kind VARCHAR, literal VARCHAR, integer_id BIGINT)")
        db.executemany("INSERT INTO base VALUES (?,?,?,?,?)", rows)
        convert = "TRUE" if mode == intake.SAFE_INTEGER else "FALSE"
        db.execute(f"""CREATE VIEW observed AS
            SELECT *, CASE WHEN kind='text' AND trim(literal)<>'' THEN literal
                           WHEN {convert} AND kind='integer' AND integer_id BETWEEN -9007199254740991 AND 9007199254740991
                             THEN CAST(integer_id AS VARCHAR) END identifier
              FROM base WHERE m BETWEEN '2026-01' AND '2026-02'""")
        summary = f"""COUNT(*), COUNT(identifier), COUNT(*) FILTER (WHERE kind='null'),
                     COUNT(*) FILTER (WHERE kind<>'null' AND identifier IS NULL),
                     COUNT(*) FILTER (WHERE kind='integer' AND identifier IS NOT NULL),
                     COUNT(*) FILTER (WHERE NOT {convert} AND kind='integer'
                                      AND integer_id BETWEEN -9007199254740991 AND 9007199254740991),
                     COUNT(*) FILTER (WHERE kind='integer' AND (integer_id>9007199254740991 OR integer_id < -9007199254740991)),
                     COUNT(*) FILTER (WHERE kind='float'), COUNT(*) FILTER (WHERE kind='boolean'),
                     COUNT(DISTINCT identifier), COUNT(identifier)-COUNT(DISTINCT identifier),
                     'complete', CASE WHEN COUNT(identifier)=COUNT(*) THEN 'complete'
                          WHEN COUNT(identifier)>0 THEN 'partial' ELSE 'none' END"""
        by_group = db.execute(f"SELECT m,branch,{summary} FROM observed GROUP BY m,branch ORDER BY m,branch").fetchall()
        return (
            db.execute(f"SELECT {summary} FROM observed").fetchone(),
            db.execute(f"SELECT m,{summary} FROM observed GROUP BY m ORDER BY m").fetchall(),
            [(m, "R00001" if branch=="east-private" else "R00002", *rest) for m,branch,*rest in by_group],
        )


def values(row, cols):
    return tuple(row[c] for c in cols)


def assert_pack(data, expected, *, groups=True):
    assert values(data[SUMMARY][0], OUT) == expected[0]
    assert [values(x, BY_MONTH) for x in data[MONTH]] == expected[1]
    if groups:
        assert [values(x, BY_GROUP) for x in data[GROUP]] == expected[2]
    else:
        assert GROUP not in data
    assert data[SUMMARY][0]["status"] == "incomplete_identifiers"
    assert "扫描完整；仅部分编号有效" == data[SUMMARY][0]["status_label"]
    assert not any(x in json.dumps(data, ensure_ascii=False) for x in
                   ("east-private","west-private","Private synthetic","out-of-period-sentinel",'"001"'))


@pytest.mark.parametrize("mode", [intake.TEXT_ONLY, intake.SAFE_INTEGER])
def test_explicit_interpretation_matches_typed_sql(mode):
    params = {**PARAMS, **({intake.ID_MODE: mode, intake.GROUP_ROWS: True} if mode==intake.SAFE_INTEGER else {})}
    module = Module()
    wanted = [row for row in FIXTURE if row[0] < "2026-03"]
    rows = [{"_source": source(row)} for row in wanted]
    data = module.normalize_pages(MetricDefinition("intake","duplicate_groups",params=params),
                                  [rows[:3], rows[3:]], {"data_profile":{"field_types": FIELDS}})
    assert_pack(data, sql_oracle(mode), groups=mode==intake.SAFE_INTEGER)
    catalog = describe("duplicate_groups", params)["rowSets"]
    for name in (SUMMARY, MONTH, *((GROUP,) if mode==intake.SAFE_INTEGER else ())):
        assert set(catalog[name]) == set(data[name][0])


def test_empty_no_valid_range_and_invalid_options():
    ctx = {"data_profile":{"field_types": FIELDS}}
    module = Module()
    d = MetricDefinition("intake","duplicate_groups",params={**PARAMS,intake.GROUP_ROWS:True})
    empty = module.normalize_pages(d,[],ctx)
    assert empty[SUMMARY][0]["id_coverage_state"] == "empty" and empty[GROUP] == []
    bad = module.normalize_pages(d,[[{"_source":source(("2026-02","east-private",True))}]],ctx)
    assert bad[SUMMARY][0]["id_coverage_state"] == "none"
    assert bad[GROUP][0]["distinct_ids"] == bad[GROUP][0]["id_excess"] == 0
    for partial in ({intake.ID_MODE:"stringify"}, {intake.GROUP_ROWS:"yes"}):
        with pytest.raises(ValueError,match="编号解释"):
            intake.Rules.parse({**PARAMS,**partial},ctx["data_profile"])


def test_live_keyword_mixed_source_and_formal_word_excel(tmp_path, monkeypatch):
    from importlib import import_module

    from docx import Document
    from elasticsearch import Elasticsearch
    from fastapi.testclient import TestClient
    from openpyxl import load_workbook

    from terminator.api.profiles_io import write_profile
    from terminator.config.settings import get_settings

    url = os.environ.get("DAT_TEST_ES_INTAKE_853_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_INTAKE_853_URL for an isolated loopback Elasticsearch")
    split = urlsplit(url)
    assert split.hostname in {"localhost","127.0.0.1","::1"} and split.port and not split.username
    index = "dat-test-intake-mixed-853-" + uuid4().hex
    name = "synthetic_mixed_intake_853"
    path = tmp_path/"profiles"/name
    path.mkdir(parents=True)
    app = import_module("terminator.api.app")
    monkeypatch.setattr(app,"REPO_ROOT",tmp_path)
    monkeypatch.setattr(app,"PROFILES_DIR",path.parent)
    monkeypatch.setenv("ES_URL",url)
    monkeypatch.setenv("ES_PROFILE_BIND_INDEX",index)
    monkeypatch.delenv("ES_USER",raising=False)
    monkeypatch.delenv("ES_USERNAME",raising=False)
    monkeypatch.delenv("ES_PASSWORD",raising=False)
    get_settings.cache_clear()
    typed = {"id":"typed","module":"duplicate_groups",**PARAMS,intake.ID_MODE:intake.SAFE_INTEGER,intake.GROUP_ROWS:True}
    strict = {"id":"strict","module":"duplicate_groups",**PARAMS}
    specs = (("全局","typed",SUMMARY,OUT),("分月","typed",MONTH,BY_MONTH),("分组","typed",GROUP,BY_GROUP),
             ("严格文本","strict",SUMMARY,OUT))
    ledgers, tables = {}, []
    for sheet,mid,rowset,cols in specs:
        columns = [{"key":key,"label":key} for key in cols]
        ledgers[sheet] = {"metric":mid,"sheets":[{"sheet_name":sheet,"rows":rowset,"columns":columns}]}
        tables.append({"type":"table","title":sheet,"metric":mid,"rows":rowset,"columns":columns,"strict_row_source":True})
    write_profile(path,{
        "data":{"engine":"elasticsearch","es_index":index,"connected_read_only":True,"date_field":"at","field_types":FIELDS},
        "metrics":{"metrics":[typed,strict]},
        "report":{"title":"合成借阅编号","heading_titles":"plain-v2","chapters":[{"id":"c","title":"报告",
            "sections":[{"id":"s","title":"编号核对","renderer":"table_section","metrics":["typed","strict"]}]}],
            "outputs":{"docx":[{"key":"docx","filename":"intake-mixed.docx"}]}},
        "render":{"ledger_filename":"intake-mixed.xlsx","ledgers":ledgers,"docx":{"preset":"formal"},
                  "content_templates":{"sections":{"s":{"blocks":tables}}}},
    })
    try:
        with Elasticsearch(url) as es:
            mapping = dict(FIELDS, at="date")
            es.indices.create(index=index,settings={"number_of_shards":1,"number_of_replicas":0},
                              mappings={"properties":{field:{"type":kind} for field,kind in mapping.items()}})
            try:
                wire = []
                for i, row in enumerate(FIXTURE):
                    record = source(row)
                    wire.append(json.dumps({"index":{"_id":f"synthetic-{i}"}}))
                    if isinstance(row[2],Decimal):
                        record["loan"] = "__ORIGINAL_FLOAT__"
                        wire.append(json.dumps(record).replace('"__ORIGINAL_FLOAT__"',str(row[2])))
                    else:
                        wire.append(json.dumps(record))
                assert not es.bulk(index=index,operations=wire,refresh="wait_for")["errors"]
                assert es.indices.get_mapping(index=index)[index]["mappings"]["properties"]["loan"]["type"] == "keyword"
                read_back = [es.get(index=index,id=f"synthetic-{i}")["_source"]["loan"] for i in (0,1,2,3,5,7,8)]
                assert [type(x) for x in read_back] == [str,str,int,bool,type(None),float,int]
                assert read_back[:3] == ["001","1",1] and read_back[-1] == UNSAFE
                expected = sql_oracle(intake.SAFE_INTEGER)
                before = sql_oracle(intake.TEXT_ONLY)[0]
                with TestClient(app.create_app()) as client:
                    start = client.post("/api/reports/run",json={"profile":name,"startDate":"2026-01-01","endDate":"2026-02-28"})
                    assert start.is_success,start.text
                    job = start.json()["jobId"]
                    until = time.monotonic()+25
                    state = {}
                    while time.monotonic()<until:
                        state = client.get(f"/api/reports/jobs/{job}").json()
                        if state["status"] not in ("queued","running"):
                            break
                        time.sleep(.1)
                    assert state["status"] == "done",state
                    manifest_path = next((tmp_path / "outputs").glob(f"*{job}/manifest.json"))
                    assert json.loads(manifest_path.read_text())["mock"] is False
                    def download(ext):
                        res = client.get(f"/api/reports/jobs/{job}/files/intake-mixed.{ext}")
                        assert res.is_success,res.text
                        return io.BytesIO(res.content)
                    with download("docx") as file:
                        text = Document(file)
                    with download("xlsx") as file:
                        book = load_workbook(file,read_only=True,data_only=True)
                        for i,(sheet,target) in enumerate(zip(("全局","分月","分组","严格文本"),([expected[0]],expected[1],expected[2],[before]),strict=True)):
                            assert list(book[sheet].values)[1:]==target
                            assert [tuple(cell.text for cell in row.cells) for row in text.tables[i].rows[1:]] == [
                                tuple(str(n) for n in record) for record in target]
                        book.close()
                    assert not any("out-of-period-sentinel" in cc.text or "Private synthetic" in cc.text
                                   for table in text.tables for rr in table.rows for cc in rr.cells)
                    print(f"LIVE {es.info()['version']['number']} job={job} Word/XLSX HTTP 200 "
                          f"explicit={expected[0]} default={before}",flush=True)
            finally:
                es.indices.delete(index=index)
    finally:
        get_settings.cache_clear()
