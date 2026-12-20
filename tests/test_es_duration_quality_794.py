from __future__ import annotations

import os
import runpy
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from elasticsearch import Elasticsearch, helpers

from terminator.analysis.metrics import execution, result_contract
from terminator.analysis.metrics.standalone import _record_scan
from terminator.analysis.metrics.standalone.elapsed_duration_audit import Module
from terminator.config.schema import MetricDefinition
from terminator.data.query_scope import query_context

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


@pytest.mark.parametrize("total,n", [({"relation":"gte","value":8},3),({"relation":"eq","value":8},3)])
def test_never_export_partial_scan(monkeypatch,total,n):
    def forced(*_args):
        yield {"hits":{"total":total,"hits":[{"_source":r} for r in list(FIXTURE["rows"]())[:n]]}}
    monkeypatch.setattr(execution,"scroll_pages",forced)
    with pytest.raises(RuntimeError,match="准确明细总数|未读取全部分页"):
        compute(object())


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
