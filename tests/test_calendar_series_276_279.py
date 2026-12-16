from datetime import date

import pytest

from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.metrics.standalone.calendar_series import build_rows, previous_year
from terminator.analysis.portable.query import bind
from terminator.api.modules import module_schema


def config(**params):
    return dict(calendar_time_field="ts", period_start="2026-01-01", period_end="2026-01-04",
                calendar_as_of="2026-01-05", calendar_interval="day", **params)


def raw(items, **metadata):
    return dict({"items": items, "complete": True, "approximate": False, "timezone": "UTC"}, **metadata)


def test_registry_and_changing_grain_use_same_portable_contract():
    for mode in ("calendar_series", "calendar_comparison", "calendar_accumulation", "calendar_rolling"):
        assert metric_module(mode).ANALYSIS_NEEDS_CONTEXT
        schema = module_schema(mode)
        assert schema["execution"] == "portable"
        assert "rows" in schema["output_fields"]
        assert next(x for x in schema["params"] if x["key"]=="calendar_time_field")["fieldType"] == "datetime"


def test_cutoff_is_exact_in_business_timezone_and_uses_date_only_granularity():
    from terminator.config.schema import MetricDefinition

    definition = MetricDefinition(id="basis", module="calendar_series", params=
        {**config(), "calendar_as_of":"2026-01-03T12:00:00", "calendar_timezone":"+08:00"})
    m = metric_module("calendar_series")
    for kind, stop in (("datetime", "2026-01-03 04:00:00"), ("date", "2026-01-04")):
        c = {"data_profile":{"field_types":{"ts":kind}}}
        q = bind(m.build_analysis(definition, c),c)
        assert str(next(p.values[0] for p in q.where if p.op=="lt"))==stop


def test_empty_partial_future_and_retrieval_failure_are_distinct():
    p = {**config(), "calendar_as_of":"2026-01-03T12:00:00"}
    a = build_rows("calendar_series",p,raw([dict(period="2026-01-01",observations=1)]),{})
    assert [r["value"] for r in a["rows"]]==[1,0,None,None]
    assert [r["coverage"] for r in a["rows"]]==["完整","完整","未完结或部分覆盖","尚未观察"]
    assert not build_rows("calendar_series",p,raw([],complete=False),{})["rows"]
    clipped = build_rows("calendar_series",p,raw([]),{"start_date":"2026-01-02","end_date":"2026-01-02"})
    assert [r["coverage"] for r in clipped["rows"]]==["未覆盖","完整","未覆盖","未覆盖"]


def test_no_nonexistent_leap_day_or_iso_week_year_reference():
    assert previous_year(date(2024,2,29),"day") is None
    assert previous_year(date.fromisocalendar(2020,53,1),"week") is None
    assert previous_year(date.fromisocalendar(2021,1,1),"week") == date.fromisocalendar(2020,1,1)


def test_running_windows_ignore_invalid_value_even_when_missing_periods_fill_zero():
    p = config(calendar_measure="sum", calendar_gaps="gap_zero", window_periods=3,min_periods=2)
    source = [dict(period="2026-01-01",observations=1,value=3),
              dict(period="2026-01-02",observations=1,value=None),
              dict(period="2026-01-04",observations=1,value=12)]
    a = build_rows("calendar_rolling",p,raw(source),{})
    assert a["rows"][1]["state"]=="无有效值"
    assert a["rows"][1]["window_sum"] is None
    row=a["rows"][-1]
    assert [row[k] for k in ("valid_points","observed_points","window_sum","window_avg")]==[2,1,12,6]
    b = build_rows("calendar_rolling",{**p,"include_current":False},raw(source),{})
    assert b["rows"][0]["window_end"] is None
    assert b["rows"][-1]["window_sum"] == 3
    assert b["rows"][-1]["window_end"] == "2026-01-03"
    with pytest.raises(ValueError,match="最少有效期"):
        build_rows("calendar_rolling",{**p,"min_periods":4},raw(source),{})


def test_real_es_business_offset_week_and_observation_cutoff():
    import os
    import uuid
    from elasticsearch import Elasticsearch
    from terminator.analysis.metrics.execution import execute_metrics

    url=os.getenv("TEST_ES_URL")
    if not url:
        pytest.skip("no isolated TEST_ES_URL")
    es=Elasticsearch(url)
    index="test_calendar_series_"+uuid.uuid4().hex
    try:
        es.indices.create(index=index,mappings={"properties":{"ts":{"type":"date"},"g":{"type":"keyword"}}})
        for i,stamp in enumerate(("2026-01-04T15:59:00Z", "2026-01-04T16:00:00Z", "2026-01-05T05:00:00Z")):
            es.index(index=index,id=str(i),document={"ts":stamp,"g":"A"})
        es.indices.refresh(index=index)
        p={**config(),"period_start":"2026-01-04","period_end":"2026-01-11","calendar_interval":"week",
           "calendar_timezone":"+08:00","calendar_as_of":"2026-01-05T12:00:00"}
        context={"es_index":index,"data_profile":{"field_types":{"ts":"datetime","g":"keyword"},"engine":"elasticsearch"}}
        out=execute_metrics(es,("cal",),[dict(id="cal",module="calendar_series",**p)],context)["cal"]
        assert [(r["period"],r["value"],r["coverage"]) for r in out["rows"]]==[
            ("2025-12-29",1,"未完结或部分覆盖"),("2026-01-05",1,"未完结或部分覆盖")]
    finally:
        if es.indices.exists(index=index):
            es.indices.delete(index=index)
        es.close()
