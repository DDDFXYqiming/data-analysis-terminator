from __future__ import annotations

import importlib
import io
import json
import random
import time

import duckdb
import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.duplicate_exact import (
    DIAG_COUNTS, DIAG_GROUPS, DIAG_LAYERS, DIAG_SUMMARY, DIAGNOSTICS, EXCLUSIONS,
)
from terminator.analysis.metrics.standalone.duplicate_groups import Module
from terminator.api.profiles_io import write_profile
from terminator.config.schema import MetricDefinition
from terminator.data import dataset
from terminator.progress import PreviewCancelled

FIELDS = ("branch", "shelf", "body", "ticket", "month", "authority")
TYPES = dict(zip(FIELDS, ("keyword", "keyword", "text", "keyword", "keyword", "keyword"), strict=True))
ROWS = (
    ("部甲","架号敏01","原文敏 标\n点","号敏01","2026-01","yes"),
    ("部甲","架号敏01","原文敏标点","号敏01","2026-02","yes"),
    ("部甲","架号敏01","原文敏 标\n点","号敏02","2026-02","yes"),
    ("部乙","架号敏01","原文敏 标\n点","号敏01","202601","yes"),
    ("部乙","架号敏01","原文敏 标\n点","号敏03","账期未知","yes"),
    ("部乙","架号敏02","原文敏标点","号敏04","2026-01","yes"),
    ("部乙","架号敏02","原文敏标点","号敏05","2026-01","yes"),
    ("部甲","架号敏02","Café","号敏05","2026-02","yes"),
    ("部甲","架号敏02","Cafe\u0301","号敏06","2026-02","yes"),
    ("部甲","架号敏02","Café","号敏07","2026-02","yes"),
    ("部甲","架号敏02","Cafe\u0301","号敏07","2026-02","yes"),
    ("部甲","架号敏01","　\t","号敏08","2026-01","yes"),
    ("部甲","架号敏01","*",None,"2026-01","yes"),
    ("部甲","架号敏01","孤","号敏09","2026-01","yes"),
    ("部甲",None,"键缺敏例","号敏10","2026-01","yes"),
    (None,"架号敏01","地点缺敏例","号敏11","2026-01","yes"),
    ("部甲","架号敏01","原文敏 标\n点","号敏99","2026-01","deny"),
)


def settings(raw=True, month=True, blanks="exclude", *, limit=30, minimum=2):
    return {DIAGNOSTICS: True, "province_field": "branch", "grid_field": "shelf", "content_field": "body",
            "record_field": "ticket", "duplicate_month_field": "month", "duplicate_key":
            "province_grid_raw" if raw else "legacy_grid_normalized",
            "duplicate_window": "per_month" if month else "combined", "duplicate_blank_keys": blanks,
            "duplicate_min_repeats": minimum, "min_chars": 2, "top_size": limit}


def reference(raw, month, blanks, minimum=2):
    """Independent DuckDB transforms and grouped SQL, not the production sorter."""
    with duckdb.connect(":memory:", config={"threads": 1}) as sql:
        sql.execute("CREATE TABLE borrowed(branch VARCHAR,shelf VARCHAR,body VARCHAR,ticket VARCHAR,month VARCHAR,authority VARCHAR)")
        sql.executemany("INSERT INTO borrowed VALUES (?,?,?,?,?,?)", ROWS)
        body = "body" if raw else "regexp_replace(body, '[[:space:]　]+', '', 'g')"
        mask = "OR trim(txt,'＊*')=''" if not raw else ""
        sql.execute(f"""CREATE VIEW classified AS
            WITH prepared AS (
              SELECT coalesce(branch,'') branch,coalesce(shelf,'') shelf,coalesce({body},'') txt,ticket,
              CASE WHEN regexp_full_match(month,'2026-?0[12]') THEN '2026-' || right(month,2) ELSE '' END AS p
              FROM borrowed WHERE authority='yes'
            )
            SELECT *, {'branch' if raw else "''"} AS root, {'p' if month else "''"} AS win,
              CASE WHEN regexp_replace(txt,'[[:space:]　]+','','g')='' {mask} THEN 'blank_content'
                   WHEN length(txt)<2 THEN 'short_content'
                   WHEN {raw and blanks == "exclude"} AND branch='' THEN 'blank_province'
                   WHEN {blanks == "exclude"} AND shelf='' THEN 'blank_grid'
                   WHEN {month} AND p='' THEN 'unknown_month' ELSE '' END AS reason
            FROM prepared""")
        sql.execute("""CREATE TEMP TABLE batches AS
             SELECT root,win,shelf,txt,count(*) AS n FROM classified WHERE reason=''
             GROUP BY ALL HAVING count(*)>=?""", [minimum])
        groups = sql.execute("""SELECT b.win, count(*) n, count(DISTINCT d.ticket),
                 count(DISTINCT nullif(d.branch,'')),count(DISTINCT nullif(d.p,''))
                 FROM batches b JOIN classified d USING(root,win,shelf,txt) WHERE d.reason=''
                 GROUP BY b.root,b.shelf,b.txt,b.win ORDER BY n DESC,b.root,b.win,b.shelf,b.txt""").fetchall()
        reasons = dict(sql.execute("SELECT reason,count(*) FROM classified WHERE reason<>'' GROUP BY reason").fetchall())
        period = {}
        for name, count, passed in sql.execute("SELECT p,count(*),count(*) FILTER (WHERE reason='') FROM classified GROUP BY p").fetchall():
            period[name or None] = (count,passed,0,0,0)
        for name, g, n, excess in sql.execute("""
             SELECT p,count(*),sum(n),sum(n-1) FROM (
                 SELECT d.p,b.root,b.win,b.shelf,b.txt,count(*) AS n
                 FROM batches b JOIN classified d USING(root,win,shelf,txt)
                 WHERE d.reason='' GROUP BY ALL
             ) GROUP BY p""").fetchall():
            period[name or None] = (*period[name or None][:2],g,n,excess)
        return groups, reasons, period


def run(params, rows, page_size):
    allowed = [dict(zip(FIELDS, r, strict=True)) for r in rows if r[-1] == "yes"]
    pages = ([{"_source": row} for row in allowed[i:i+page_size]] for i in range(0,len(allowed),page_size))
    return Module().normalize_pages(MetricDefinition("inspection","duplicate_groups",params=params),pages,{"data_profile":{"field_types":TYPES}})


@pytest.mark.parametrize(("raw","month","blanks","minimum"), [
    (True,True,"exclude",2), (True,False,"group",2), (False,False,"exclude",2), (False,True,"group",3),
])
def test_exact_counts_match_sql_and_only_anonymous_across_pages(raw, month, blanks, minimum):
    p = settings(raw,month,blanks,minimum=minimum)
    base = run(p,ROWS,1)
    for page in (2,7,100):
        sample = list(ROWS)
        random.Random(page).shuffle(sample)
        assert run(p,sample,page) == base
    groups,reasons,period = reference(raw,month,blanks,minimum)
    legacy = run({k:v for k,v in p.items() if k != DIAGNOSTICS}, ROWS, 4)
    assert {k: legacy["exact_totals"][k] for k in DIAG_COUNTS} == base["exact_totals"]
    assert [(r["month"] or "",r["involved_rows"],r["distinct_orders"],r["region_count"],r["distinct_months"])
            for r in base[DIAG_GROUPS]] == groups
    assert dict((r["reason"],r["count"]) for r in base[EXCLUSIONS]) == reasons
    assert dict((r["bucket"],tuple(r[k] for k in ("all_rows","eligible_rows","groups","involved_rows","leave_one_excess")))
                for r in base[DIAG_LAYERS] if r["axis"]=="month") == period
    assert base["exact_totals"] == dict(zip(DIAG_COUNTS,(16,16-sum(reasons.values()),sum(reasons.values()),
        len(groups),sum(x[1] for x in groups),sum(x[1]-1 for x in groups)),strict=True))
    assert not any(mark in json.dumps(base,ensure_ascii=False) for mark in
                   ("原文敏","号敏","架号敏","部甲","部乙","Café","Cafe","账期未知"))
    assert all(base["rowset_coverage"][k]=="complete" for k in (DIAG_LAYERS,DIAG_GROUPS,DIAG_SUMMARY,EXCLUSIONS))
    schema = describe("duplicate_groups",p)
    assert set(schema["rowSets"]) == {DIAG_SUMMARY,DIAG_LAYERS,DIAG_GROUPS,EXCLUSIONS}
    trimmed = run({**p,"top_size":1},tuple(reversed(ROWS)),3)
    assert trimmed["exact_totals"] == base["exact_totals"]
    assert trimmed[DIAG_GROUPS] == base[DIAG_GROUPS][:1]
    assert trimmed["rowset_coverage"][DIAG_GROUPS] == ("limited" if len(groups)>1 else "complete")
    assert trimmed[DIAG_SUMMARY][0]["omitted_groups"] == max(len(groups)-1,0)


def test_failure_produces_no_diagnostic_and_exclusive_options(monkeypatch):
    from terminator.analysis.metrics.standalone import duplicate_exact

    close = duplicate_exact.ExactRows.close
    closed = []
    def track(self):
        closed.append(True)
        return close(self)
    monkeypatch.setattr(duplicate_exact.ExactRows,"close",track)

    def interrupted():
        yield [{"_source":dict(zip(FIELDS,ROWS[0],strict=True))}]
        raise PreviewCancelled("synthetic stop")

    module = Module()
    p = settings()
    with pytest.raises(PreviewCancelled,match="synthetic stop"):
        module.normalize_pages(MetricDefinition("exact","duplicate_groups",params=p),interrupted(),
                               {"data_profile":{"field_types":TYPES}})
    assert closed
    check = {"data_profile":{"field_types":TYPES}}
    for blocked in ({"duplicate_similar_evidence":True},{"scope":"all"},{"meaning_prompt":"ignored"}):
        with pytest.raises(ValueError,match="只读当前授权"):
            module.build_query(MetricDefinition("exact","duplicate_groups",params={**p,**blocked}),check)
    assert module.requires_exact_scan(MetricDefinition("exact","duplicate_groups",params=p))


def test_formal_anonymous_report_matches_reference(tmp_path, monkeypatch):
    title = "虚构资料重复核对"
    p = settings(False,False,"exclude",limit=2)
    name = "public_exact_855"
    profile = tmp_path/"profiles"/name
    profile.mkdir(parents=True)
    data = {"engine":"duckdb","adapter":"field_pool","dataset_id":dataset.new_id(),
            "required_fields":list(TYPES),"field_types":TYPES,
            "row_filters":[{"field":"authority","op":"eq","value":"yes"}]}
    sections = [
        ("汇总",DIAG_SUMMARY,DIAG_COUNTS+("omitted_groups",)),
        ("组诊断",DIAG_GROUPS,("group_id","involved_rows","leave_one_excess","distinct_orders")),
        ("分层",DIAG_LAYERS,("axis","bucket","involved_rows","leave_one_excess")),
    ]
    blocks,ledgers = [],{}
    for sheet,rowset,fields in sections:
        columns = [{"key":name,"label":name} for name in fields]
        blocks.append({"type":"table","title":sheet,"metric":"exact","rows":rowset,"columns":columns,"strict_row_source":True})
        ledgers[sheet] = {"metric":"exact","sheets":[{"sheet_name":sheet,"rows":rowset,"columns":columns}]}
    write_profile(profile,{"data":data,"metrics":{"metrics":[{"id":"exact","module":"duplicate_groups",**p}]},
                           "report":{"title":title,"chapters":[{"id":"c","title":"第一章","sections":[
                               {"id":"s","title":title,"renderer":"table_section","metrics":["exact"]}]}],
                               "outputs":{"docx":[{"key":"docx","filename":"diagnostic.docx"}]}},
                           "render":{"ledger_filename":"diagnostic.xlsx","ledgers":ledgers,
                                     "docx":{"preset":"formal"},"content_templates":{"sections":{"s":{"blocks":blocks}}}}})
    dataset.publish_rows(profile,data,TYPES,lambda:(len(ROWS),(dict(zip(FIELDS,r,strict=True)) for r in ROWS)),
                         replace=False,expected=0)
    package = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(package,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(package,"REPO_ROOT",tmp_path)
    reference_groups,exclusions,_ = reference(False,False,"exclude")
    expected = (16,16-sum(exclusions.values()),sum(exclusions.values()),len(reference_groups),
                sum(g[1] for g in reference_groups),sum(g[1]-1 for g in reference_groups),len(reference_groups)-2)
    with TestClient(package.create_app()) as client:
        response = client.post("/api/reports/run",json={"profile":name})
        assert response.is_success,response.text
        job = response.json()["jobId"]
        deadline = time.monotonic()+20
        while time.monotonic()<deadline:
            status = client.get(f"/api/reports/jobs/{job}").json()
            if status["status"] not in ("queued","running"):
                break
            time.sleep(.1)
        assert status["status"]=="done",status
        def download(ext):
            result = client.get(f"/api/reports/jobs/{job}/files/diagnostic.{ext}")
            assert result.status_code == 200,result.text
            return io.BytesIO(result.content)
        doc = Document(download("docx"))
        workbook = load_workbook(download("xlsx"),read_only=True,data_only=True)
        assert len(doc.tables)==3
        assert [c.text for c in doc.tables[0].rows[1].cells] == list(map(str,expected))
        assert list(workbook["汇总"].values)[1] == expected
        assert len(list(workbook["组诊断"].values)) == 3
        all_cells = [cell.text for t in doc.tables for row in t.rows for cell in row.cells]
        assert not any(mark in "".join(all_cells) for mark in ("原文敏","号敏","架号敏","部甲","部乙"))
        print(f"FORMAL {job}: Word/XLSX HTTP 200, {expected}")


def test_diagnostic_stops_before_demo_and_invalid_binding_does_not_save(tmp_path, monkeypatch):
    from terminator.data.source import requires_real

    package = importlib.import_module("terminator.api.app")
    name = "public_diagnostic_source_failure"
    target = tmp_path / "profiles" / name
    target.mkdir(parents=True)
    legacy = {"id": "exact", "module": "duplicate_groups"}
    cfg = {"data":{"engine":"elasticsearch","es_index":"synthetic-only-unavailable",
                   "field_types":TYPES,"required_fields":list(TYPES)},
           "metrics":{"metrics":[legacy]},"report":{"title":"合成，不连接 ES"}}
    write_profile(target,cfg)
    monkeypatch.setattr(package,"PROFILES_DIR",target.parent)
    monkeypatch.setattr(package,"REPO_ROOT",tmp_path)
    mock_calls = []

    def unreachable(*_a, **_kw):
        raise RuntimeError("synthetic source unreachable")

    monkeypatch.setattr(package.modules,"run_metric_preview",unreachable)
    monkeypatch.setattr(package.mock_data,"metric_preview",
                        lambda module, _metric: mock_calls.append(module) or {"synthetic_sentinel": True})
    diagnostic = {**legacy,**settings()}
    assert requires_real({**cfg,"metrics":{"metrics":[diagnostic]}})
    assert not requires_real(cfg)
    metrics_file = next(target.glob("metrics.*"))
    snapshot = metrics_file.read_bytes()
    with TestClient(package.create_app()) as client:
        failure = client.post("/api/metrics/preview",json={"profile":name,"metric":diagnostic})
        assert failure.status_code == 400 and "真实试跑失败" in failure.text
        assert mock_calls == [] and "synthetic_sentinel" not in failure.text
        unchanged = client.post("/api/metrics/preview",json={"profile":name,"metric":legacy})
        assert unchanged.status_code == 200 and unchanged.json()["mock"] is True and mock_calls == ["duplicate_groups"]
        bad = client.post(f"/api/profiles/{name}/metrics",json={**legacy,"expected_metric":json.dumps(legacy),
            "params":{**settings(),"content_field":"ticket"}})
        assert bad.status_code == 400 and "精确诊断须明确选择" in bad.text,bad.text
        assert metrics_file.read_bytes() == snapshot
