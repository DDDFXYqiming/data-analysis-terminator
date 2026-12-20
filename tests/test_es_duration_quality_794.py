from __future__ import annotations

import importlib
import os
import shutil
import runpy
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from elasticsearch import Elasticsearch, helpers
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from terminator.analysis.metrics import execution, result_contract
from terminator.analysis.metrics.standalone import _record_scan
from terminator.analysis.metrics.standalone.elapsed_duration_audit import Module
from terminator.api.schema_samples import from_schema
from terminator.config.profile import read_profile
from terminator.config.schema import MetricDefinition
from terminator.data.es_client import IncompleteSearch
from terminator.data.query_scope import query_context
from terminator.render.xlsx_ledger import render_ledger

ROOT = Path(__file__).resolve().parents[1] / "profiles" / "legacy_es_quality_794"
FIXTURE = runpy.run_path(str(ROOT / "seed.py"))
DATA = yaml.safe_load((ROOT / "data.yaml").read_text(encoding="utf8"))
METRIC = yaml.safe_load((ROOT / "metrics.yaml").read_text(encoding="utf8"))["metrics"][0]


def compute(es, data=None, metric=METRIC, *, start=None, end=None):
    data = data or DATA
    ctx = {**query_context(start, end, data, ""), "data_profile": data}
    return execution.execute_metrics(es, (metric["id"],), [metric], ctx)[metric["id"]]


def verify(data, added=False):
    detail = data["quality_detail_rows"]
    assert {item["axis4"] for item in detail} == ({"2026-01","2026-02","2026-03","2026-04"} if added else
                                                {"2026-01","2026-02","2026-04"})
    groups = {(row["axis1"], row["axis4"], row["axis5"]): row for row in detail}
    first = groups["北","2026-01","00:00–06:00"]
    assert (first["axis2"],first["axis3"],first["axis6"]) == ("C01","D01","设备")
    assert tuple(first[k] for k in ("count","matched","timely","resolved","valid_score","low_score","completed",
                                    "valid_duration","overdue","time_equal")) == (3,2,1,2,3,2,3,3,1,1)
    assert first["mean_score"] == 3.5 and first["overdue_pct"] == pytest.approx(100/3)
    south = groups["南","2026-01","06:00–12:00"]
    assert south["axis3"] == "D01" and south["count"] == 1 and south["time_equal"] == 1
    assert south["matched_pct"] == 0 and south["overdue_pct"] is None and south["mean_score"] is None
    assert groups["北","2026-02","12:00–18:00"]["axis3"] is None
    assert groups["北","2026-02","12:00–18:00"]["time_reversed"] == 1
    assert groups["南","2026-02",None]["time_invalid"] == 1
    [summary] = data["quality_summary_rows"]
    assert tuple(summary[k] for k in ("count","valid_score","low_score","completed","valid_duration",
                                      "overdue","time_reversed","time_equal")) == (
        (10,7,4,9,6,2,1,3) if added else (8,5,3,7,4,1,1,2)
    )
    for key in ("count","valid_score","low_score","valid_duration","overdue","time_reversed"):
        assert sum(r[key] for r in detail) == summary[key]
    declared = result_contract.describe(METRIC["module"], METRIC)["rowSets"]
    assert set(first) == set(declared["quality_detail_rows"]) and set(summary) == set(declared["quality_summary_rows"])
    evidence = data["quality_low_score_rows"]
    [proven] = data["quality_low_score_summary"]
    assert proven["status"] == "full" and proven["low_total"] == proven["rows_returned"] == len(evidence) == summary["low_score"]
    assert proven["rows_omitted"] == 0 and proven["low_upper_inclusive"] == 4.5
    assert sum(row["at_upper_bound"] for row in evidence) == (2 if added else 1)
    assert [row["score"] for row in evidence] == ([1, 4.5, 4.5, 3] if added else [1, 4.5, 3])
    assert all(set(row) == {"month", "score", "at_upper_bound"} for row in evidence)
    assert "synthetic-" not in str(evidence) and "D01" not in str(evidence)
    missing = {(row["region"], row["role"]): row for row in data["quality_region_missing_rows"]}
    assert missing["北", "评分"]["missing_count"] == 0  # includes a nonblank score of zero.
    assert missing["北", "字段：county"]["missing_count"] == 1
    assert missing["南", "评分"]["missing_count"] == 1
    assert missing["南", "评分"]["present_count"] == (2 if added else 1)  # nonblank malformed score is present.
    if added:
        mar_south = groups["南","2026-03","06:00–12:00"]
        assert mar_south["mean_hours"] == mar_south["overdue_pct"] == 0
        assert groups["北","2026-03","06:00–12:00"]["overdue"] == 1


def defn(params=METRIC):
    return MetricDefinition(id=METRIC["id"], module=METRIC["module"],
                            params={key: value for key,value in params.items() if key not in {"module","id"}})


def test_scope_validation_and_legacy_shape():
    module = Module()
    meta = {"data_profile":DATA}
    for axes in (["not_allowed"], ["@instant"], ["region","region"]):
        with pytest.raises(ValueError):
            module.build_query(defn({**METRIC, "duration_quality_axes":axes}),meta)
    with pytest.raises(ValueError,match="授权"):
        module.build_query(defn({**METRIC, "scope":"all"}),meta)
    old = {key:value for key,value in METRIC.items() if not key.startswith("duration_quality_")}
    assert "quality_detail_rows" not in module.normalize_pages(defn(old), [], meta)
    data = module.normalize_pages(defn(), [[{"_source":r} for r in FIXTURE["rows"]()]],meta)
    verify(data)


def test_evidence_limits_and_never_clone_source_fields():
    module = Module()
    source = list(FIXTURE["rows"]())
    source[0].update(rid="raw-business-key", theme="https://private.example/record", timely=False)
    source[3]["region"] = None

    def evaluate(**overrides):
        return module.normalize_pages(defn({**METRIC, **overrides}), [[{"_source": r} for r in source]], {"data_profile": DATA})

    sample = evaluate(duration_quality_low_detail="sample", duration_quality_low_detail_limit=1)
    assert "quality_low_score_rows" not in sample
    rows = sample["quality_low_score_sample_rows"]
    assert rows == [{"month": "2026-01", "score": 1, "at_upper_bound": False}]
    assert sample["truncatedRowSets"] == ["quality_low_score_sample_rows"]
    assert "quality_low_score_rows" not in result_contract.describe(
        METRIC["module"], {**METRIC, "duration_quality_low_detail": "sample"}
    )["rowSets"]
    assert sample["quality_low_score_summary"][0]["rows_omitted"] == 2
    assert sample["quality_summary_rows"][0]["low_score"] == 3
    assert all(mark not in str(rows) for mark in ("https:", "raw-business-key", "设备", "D01"))
    limited = evaluate(duration_quality_low_detail_limit=2)
    assert limited["quality_low_score_rows"] == [] and limited["quality_low_score_summary"][0]["status"] == "over_limit"
    limited = evaluate(duration_quality_low_max=1)
    assert limited["quality_low_score_summary"][0]["low_total"] == 1
    assert limited["quality_low_score_rows"][0]["at_upper_bound"] is True
    unconfigured = {key:value for key,value in METRIC.items() if key != "duration_quality_resolved_field"}
    value = module.normalize_pages(defn(unconfigured), [[{"_source":r} for r in source]], {"data_profile": DATA})
    missing = {(row["region"], row["role"]): row for row in value["quality_region_missing_rows"]}
    assert missing["北", "解决"]["state"] == "not_configured" and missing["北", "解决"]["missing_count"] is None
    assert missing["北", "及时"]["missing_count"] == 0 and missing[None, "评分"]["observed"] == 1
    for name in ("quality_low_score_rows", "quality_low_score_summary", "quality_region_missing_rows"):
        assert set(result_contract.describe(METRIC["module"], METRIC)["rowSets"][name]) == set(value[name][0])
    legacy = evaluate(duration_quality_low_detail=None, duration_quality_region_missing=False,
                      duration_quality_missing_fields=[])
    assert all(name not in legacy for name in ("quality_low_score_rows", "quality_region_missing_rows"))


@pytest.mark.parametrize("mode,limit,threshold,evidence,upstream,note,written", [
    ("full", 1, 4.5, "quality_low_score_rows", "limited", "上游结果不完整，未写入数据行", 0),
    ("sample", 1, 4.5, "quality_low_score_sample_rows", "limited", "", 1),
    ("full", 5, 1, "quality_low_score_rows", "unknown", "所选口径没有数据行", 0),
])
def test_real_workbook_scope_negatives(tmp_path, mode, limit, threshold, evidence, upstream, note, written):
    rows = list(FIXTURE["rows"]())
    if threshold == 1:
        rows = rows[1:]  # Minimum observed score in your chosen period is now above the low cutoff.
    metric = defn({**METRIC, "duration_quality_low_detail": mode,
                   "duration_quality_low_detail_limit": limit, "duration_quality_low_max": threshold})
    result = Module().normalize_pages(metric, [[{"_source": r} for r in rows]], {"data_profile": DATA})
    config = {"ledger_directory": True, "ledgers": {"quality": {"metric": metric.id, "sheets": [
        {"sheet_name": "低分", "rows": evidence, "strict_row_source": True, "limit_unbounded": True,
         "columns": [{"key": "score", "label": "评分"}]},
        {"sheet_name": "完整概要", "rows": "quality_summary_rows", "strict_row_source": True,
         "columns": [{"key": "low_score", "label": "低分总量"}]},
    ]}}}
    receipt = []
    out = render_ledger({"metric_results": {metric.id: result}}, config, tmp_path/"actual.xlsx", receipt=receipt)
    with open(out, "rb") as file:
        workbook = load_workbook(file, read_only=False, data_only=True)
        try:
            assert len(list(workbook["低分"].values)) - 1 == written
            found = list(workbook["目录"].values)[1]
            assert found[6] == written and note in found[9]
            if upstream == "limited":
                assert "不是业务全量" in found[13] and "所选口径没有数据行" not in found[9]
            assert receipt[0]["written"] == written and receipt[0]["upstream"] == upstream
            assert receipt[1]["upstream"] != "limited" and receipt[1]["written"] == 1
            expected = 0 if threshold == 1 else 3
            assert workbook["完整概要"]["A2"].value == expected
        finally:
            workbook.close()


@pytest.mark.parametrize("total,n", [({"relation":"gte","value":8},3),({"relation":"eq","value":8},3)])
def test_never_export_partial_scan(monkeypatch,total,n):
    def forced(*_args):
        yield {"hits":{"total":total,"hits":[{"_source":r} for r in list(FIXTURE["rows"]())[:n]]}}
    monkeypatch.setattr(execution,"scroll_pages",forced)
    with pytest.raises(RuntimeError,match="准确明细总数|未读取全部分页"):
        compute(object())


def test_preview_scan_failure_is_not_a_sample(monkeypatch, tmp_path):
    from terminator.api import modules

    app = importlib.import_module("terminator.api.app")
    profile = tmp_path / "profiles" / ROOT.name
    shutil.copytree(ROOT, profile)
    monkeypatch.setattr(app, "PROFILES_DIR", profile.parent)
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    assert METRIC["id"] not in from_schema(read_profile(str(profile)), [METRIC])

    def broken(*_args, **_kwargs):
        raise IncompleteSearch("分页没有达到精准计数")

    monkeypatch.setattr(modules, "run_metric_preview", broken)
    with TestClient(app.create_app()) as client:
        new = client.post("/api/metrics/preview", json={"profile": profile.name, "metric": METRIC})
        assert new.status_code == 400 and "真实试跑失败" in new.text and "mock" not in new.json()
        standard = {k: v for k, v in METRIC.items() if not k.startswith("duration_quality_")}
        old = client.post("/api/metrics/preview", json={"profile": profile.name, "metric": standard})
        assert old.status_code == 200 and old.json()["mock"] is True


def test_real_es_pages_and_followup_month(monkeypatch):
    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for isolated Elasticsearch")
    index = "dat-test-es-quality-" + uuid4().hex
    data = {**DATA,"es_index":index}
    # Three real ES scroll pages at baseline, four after the append.
    monkeypatch.setattr(_record_scan,"_PAGE_SIZE",3)
    with Elasticsearch(url) as es:
        es.indices.create(index=index, settings={"number_of_replicas":0},mappings={"properties":FIXTURE["MAPPING"]})
        def add(rows):
            helpers.bulk(es, ({"_index":index,"_id":r["rid"],"_source":r,"_op_type":"create"} for r in rows),refresh=True)
        try:
            add(FIXTURE["rows"]())
            verify(compute(es,data))
            assert compute(es,data,start="2026-03-01",end="2026-03-31")["quality_detail_rows"] == []
            daily = compute(es,data,{**METRIC,"duration_quality_axes":["@day","@weekday"]})
            assert {(r["axis1"],r["axis2"]) for r in daily["quality_detail_rows"] if r["axis1"]} >= {("2026-01-08",4)}
            add(FIXTURE["rows"](append=True))
            verify(compute(es,data), added=True)
        finally:
            es.indices.delete(index=index)
