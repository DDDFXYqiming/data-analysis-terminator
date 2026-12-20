from __future__ import annotations

import importlib
import json
import os
import shutil
from uuid import uuid4

import pytest
import yaml
from elasticsearch import Elasticsearch, helpers
from fastapi.testclient import TestClient

from terminator.analysis.metrics import execution, result_contract
from terminator.analysis.metrics._llm_usage import metric_uses_llm
from terminator.analysis.metrics.standalone import _record_scan, duplicate_intake as intake, duplicate_groups
from terminator.api.schema_samples import from_schema
from terminator.config.profile import read_profile
from tests.test_es_duration_quality_794 import DATA, FIXTURE, ROOT, compute, defn

METRIC = yaml.safe_load((ROOT / "metrics.yaml").read_text(encoding="utf8"))["metrics"][1]
ROW, SUMMARY = "intake_month_rows", "intake_summary_rows"
MONTH_COLUMNS = ("observed_rows", "valid_id_rows", "distinct_ids", "regional_distinct_ids", "month_id_excess",
                 "regional_id_excess", "missing_id_rows", "invalid_id_rows", "usable_text_rows", "distinct_texts",
                 "month_text_excess", "received_sheets")


def case(data, appended=False):
    rows, [summary] = data[ROW], data[SUMMARY]
    by_month = {r["month"]: r for r in rows}
    assert list(by_month) == (["2026-01", "2026-02", "2026-03", "2026-04"] if appended else
                              ["2026-01", "2026-02", "2026-04"])
    assert tuple(by_month["2026-01"][k] for k in MONTH_COLUMNS) == (4, 3, 1, 2, 2, 1, 1, 0, 4, 3, 1, None)
    assert tuple(by_month["2026-02"][k] for k in MONTH_COLUMNS) == (3, 3, 2, 3, 1, 0, 0, 0, 3, 2, 1, None)
    if appended:
        assert tuple(by_month["2026-03"][k] for k in MONTH_COLUMNS) == (2, 2, 1, 2, 1, 0, 0, 0, 2, 1, 1, None)
    assert tuple(summary[k] for k in MONTH_COLUMNS) == (
        (10, 9, 5, 8, 4, 1, 1, 0, 10, 7, 3, None) if appended else (8, 7, 4, 6, 3, 1, 1, 0, 8, 6, 2, None)
    )
    assert summary["receipt_status"] == "missing_source"
    assert set(data) == {"id", intake.MODE, ROW, SUMMARY}
    assert not any(value in json.dumps(data, ensure_ascii=False) for value in
                   ("synthetic-intake-", "synthetic-01", '"001"', '"0002"', "北", "南"))
    declared = result_contract.describe(METRIC["module"], METRIC)
    assert set(declared["rowSets"]) == {ROW, SUMMARY}
    assert set(declared["rowSets"][ROW]) == set(rows[0])
    assert set(declared["rowSets"][SUMMARY]) == set(summary)


def test_unknown_month_missing_region_invalid_id_and_empty():
    audit = duplicate_groups.Module()
    samples = [
        {"period":"2026-01","region":"华北","order_reference":"0003","intake_body":"原文"},
        {"period":"2026-01","region":" ","order_reference":"0003","intake_body":"原文 "},
        {"period":"2026-01","region":"华北","order_reference":3,"intake_body":["原文"]},
        {"period":"未知账期形值","region":"华南","order_reference":"0003","intake_body":"原文"},
    ]
    result = audit.normalize_pages(defn(METRIC), [[{"_source": r} for r in samples]], {"data_profile": DATA})
    jan, unknown = result[ROW]
    assert [jan[k] for k in ("distinct_ids", "regional_id_rows", "regional_distinct_ids", "invalid_id_rows",
                              "missing_region_rows", "month_text_excess", "unusable_text_rows")] == [1,1,1,1,1,0,1]
    assert unknown["month"] is None and all(unknown[k] is None for k in intake.PERIOD_COUNTS)
    [summary] = result[SUMMARY]
    assert [summary[k] for k in ("observed_rows", "known_month_rows", "unknown_month_rows",
                                 "valid_id_rows", "known_month_id_rows", "month_id_excess")] == [4,3,1,3,2,1]
    assert summary["status"] == "unassigned_month"
    empty = audit.normalize_pages(defn(METRIC), [], {"data_profile": DATA})
    assert empty[ROW] == [] and empty[SUMMARY][0]["status"] == "empty"
    assert empty[SUMMARY][0]["observed_rows"] == 0 and empty[SUMMARY][0]["received_sheets"] is None


@pytest.mark.parametrize("params", [{"scope":"all"}, {"content_field":"*"}, {"record_field":"period"},
                                    {"record_field":"undeclared"}, {intake.MODE:"true"}])
def test_reject_bad_bindings(params):
    with pytest.raises(ValueError, match="入库|授权"):
        duplicate_groups.Module().build_query(defn({**METRIC, **params}), {"data_profile": DATA})


@pytest.mark.parametrize("relation", ["eq","gte"])
def test_rejects_nonexact_or_missing_pages(monkeypatch, relation):
    def partial(*args):
        yield {"hits":{"total":{"value":8,"relation":relation},"hits":[{"_source":next(FIXTURE["rows"]())}]}}
    monkeypatch.setattr(execution, "scroll_pages", partial)
    with pytest.raises(RuntimeError, match="准确明细总数|未读取全部分页"):
        compute(object(), metric=METRIC)


def test_no_legacy_model_output_or_synthetic_preview(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("入库核对不应触碰旧候选或模型")
    monkeypatch.setattr(duplicate_groups, "get_llm_client", forbidden)
    monkeypatch.setattr(duplicate_groups, "_meanings", forbidden)
    selected = {**METRIC,"meaning_prompt":"保留旧字段但不执行","reason_prompt":"不可运行"}
    assert not metric_uses_llm(selected)
    raw = duplicate_groups.Module().normalize_pages(defn(selected), [[{"_source": r} for r in FIXTURE["rows"]()]],
                                                 {"data_profile": DATA})
    case(raw)
    cfg = read_profile(str(ROOT))
    assert METRIC["id"] not in from_schema(cfg, [METRIC])
    legacy = {k:v for k,v in METRIC.items() if not k.startswith("duplicate_intake_")}
    assert metric_uses_llm({**legacy,"reason_prompt":"已存在"})
    assert ROW not in result_contract.describe("duplicate_groups",legacy)["rowSets"]


def es_url():
    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for isolated Elasticsearch")
    return url


def test_actual_three_then_four_pages(monkeypatch):
    url = es_url()
    idx = "dat-test-intake-" + uuid4().hex
    data = {**DATA, "es_index":idx}
    monkeypatch.setattr(_record_scan,"_PAGE_SIZE",3)
    with Elasticsearch(url) as es:
        es.indices.create(index=idx,settings={"number_of_replicas":0},mappings={"properties":FIXTURE["MAPPING"]})
        try:
            for appended in (False,True):
                helpers.bulk(es, ({"_index":idx,"_id":r["rid"],"_source":r,"_op_type":"create"}
                                  for r in FIXTURE["rows"](append=appended)),refresh=True)
                case(compute(es,data,METRIC),appended)
        finally:
            es.indices.delete(index=idx)


def test_actual_empty_index_is_not_absent_index(monkeypatch, tmp_path):
    url = es_url()
    idx = "dat-test-intake-source-" + uuid4().hex
    package = importlib.import_module("terminator.api.app")
    profile = tmp_path / "profiles" / ROOT.name
    shutil.copytree(ROOT, profile)
    (profile/"data.yaml").write_text(yaml.safe_dump({**DATA,"es_index":idx}),encoding="utf8")
    monkeypatch.setattr(package,"PROFILES_DIR",profile.parent)
    monkeypatch.setattr(package,"REPO_ROOT",tmp_path)
    monkeypatch.setenv("ES_URL",url)
    app = package.create_app()
    with Elasticsearch(url) as es, TestClient(app) as client:
        req = {"profile":profile.name,"metric":METRIC}
        missing = client.post("/api/metrics/preview",json=req)
        assert missing.status_code == 400 and "真实试跑失败" in missing.text and "mock" not in missing.json()
        es.indices.create(index=idx,settings={"number_of_replicas":0},mappings={"properties":FIXTURE["MAPPING"]})
        try:
            empty = client.post("/api/metrics/preview",json=req)
            assert empty.status_code == 200 and empty.json()["mock"] is False, empty.text
            data = empty.json()["data"]
            assert data[ROW] == [] and data[SUMMARY][0]["status"] == "empty"
            assert data[SUMMARY][0]["observed_rows"] == 0 and data[SUMMARY][0]["received_sheets"] is None
        finally:
            es.indices.delete(index=idx)
