import importlib
import json

import pytest
from fastapi.testclient import TestClient

from terminator.analysis.metrics.standalone.elapsed_duration_audit import Module, Rules
from terminator.api.modules import module_schema
from terminator.config.schema import MetricDefinition


FIELDS = {
    "duration_start_field":"opened", "duration_end_field":"closed", "duration_status_field":"state",
    "duration_status_values":["2"], "duration_region_field":"region", "duration_category_field":"kind",
    "duration_flag_field":"old_mark",
}


def record(start, end, state=2, region="北", kind="甲", mark="旧及时"):
    return {"_source":{"opened":start,"closed":end,"state":state,"region":region,"kind":kind,"old_mark":mark}}


def fixture():
    return [
        record("2026-03-06T00:00:00", "2026-03-06T00:00:00"),
        record("2026-03-07T06:00:00", "2026-03-08T06:00:00", region="南"),
        record("2026-03-08T18:00:00", "2026-03-09T18:00:01", kind="乙", mark="旧超时"),
        record("2026-02-27T12:00:00", "2026-02-28T18:00:00", state=1),
        record("2026-03-04T12:00:00", "2026-03-04T11:00:00", region="南"),
        record("2026-03-05T05:00:00", None),
    ]


def run(rows, **params):
    mod = Module()
    definition = MetricDefinition(id="audit",module=mod.module,params={**FIELDS, **params})
    return mod.normalize_pages(definition, [rows[:2],rows[2:]],{})


def test_strict_24h_and_denominator_separate_business_and_time_validity():
    source = fixture()
    before = json.dumps(source)
    got = run(source)
    assert json.dumps(source) == before  # Work on original records without changing marker fields.
    assert got["duration_totals"] == {
        "total":6, "valid":3, "overdue":1, "within_limit":2, "excluded":3, "denominator":3, "overdue_pct":33.33,
    }
    assert {row["reason_code"]:row["count"] for row in got["exclusion_rows"]} == {
        "status_ineligible":1,"reversed":1,"end_missing":1,
    }
    assert {row["reason_code"]:row["count"] for row in got["time_quality_rows"]} == {"valid":4,"reversed":1,"end_missing":1}
    feb, mar = got["month_rows"]
    assert (feb["key"], feb["total"], feb["overdue_pct"]) == ("2026-02", 1, None)
    assert (mar["key"], mar["total"], mar["valid"], mar["overdue"]) == ("2026-03", 5, 3, 1)
    assert {row["key"]:row["total"] for row in got["flag_rows"]} == {"旧超时":1,"旧及时":5}

    for name in ("month", "region", "category", "weekday", "day_type", "slot", "flag", "cross"):
        rows = got[name + "_rows"]
        for key in ("total","valid","overdue","within_limit","excluded","denominator"):
            assert sum(row[key] for row in rows) == got["duration_totals"][key], (name,key)
    assert next(row for row in got["day_type_rows"] if row["key"]=="weekend")["overdue_pct"] == 50
    assert set(row["key"] for row in got["slot_rows"]) == {"00:00–06:00","06:00–12:00","12:00–18:00","18:00–24:00"}
    all_rows = run(source, duration_denominator="all_rows")["duration_totals"]
    assert all_rows == {**got["duration_totals"], "denominator":6, "overdue_pct":16.67}


def test_a_bad_clock_retains_entire_unassigned_bucket_and_optional_source_month():
    rows = [
        record("not-date","2026-03-08T00:00:00"),
        record("2026-03-01","2026-03-02T00:00:00"),
        record(None,"2026-03-10T00:00:00",state=None),
        record("2026-03-02T04:00:00","bad"),
    ]
    rows[0]["_source"]["batch_month"] = "202603"
    result = run(rows,duration_month_field="batch_month")
    assert result["duration_totals"]["overdue_pct"] is None
    assert {row["reason_code"]:row["count"] for row in result["time_quality_rows"]} == {
        "start_invalid":2, "start_missing":1, "end_invalid":1,
    }
    assert next(row for row in result["month_rows"] if row["key"]=="2026-03")["excluded"] == 1
    assert next(row for row in result["weekday_rows"] if row["key"] is None)["total"] == 3
    assert sum(row["total"] for row in result["cross_rows"]) == 4
    assert sum(row["count"] for row in result["exclusion_rows"]) == 4


def test_exact_millisecond_and_fixed_offset_apply_before_time_buckets():
    rows = [
        record("2026-02-28T16:00:00Z","2026-03-02T00:00:00+08:00"),
        record("20260228160000","2026-03-02T00:00:00.001+08:00"),
        record("2026-03-01T00:00:00+08:00","2026-03-02T00:00:00.001+08:00"),
    ]
    got = run(rows,duration_timezone="+08:00")
    assert got["duration_totals"]["overdue"] == 2
    assert [(r["key"],r["total"]) for r in got["month_rows"]] == [("2026-02",1),("2026-03",2)]
    assert next(r for r in got["weekday_rows"] if r["key"]==7)["total"] == 2


@pytest.mark.parametrize("params", [
    {"duration_end_field":"opened"}, {"duration_status_values":[]}, {"duration_limit_hours":-1},
    {"duration_denominator":"guessed"}, {"duration_slot_hours":5}, {"duration_timezone":"Asia/Taipei"},
])
def test_invalid_rules_cannot_be_silently_misclassified(params):
    with pytest.raises(ValueError):
        Rules.parse({**FIELDS, **params}, {})


def test_form_can_save_the_metric_without_models_and_invalid_edit_leaves_config_intact(tmp_path, monkeypatch):
    api = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(api, "PROFILES_DIR", tmp_path)
    profile = tmp_path/"audit"
    profile.mkdir()
    path = profile/"metrics.json"
    path.write_text('{"metrics":[]}')
    (profile/"report.json").write_text("{}")
    (profile/"data.json").write_text(json.dumps({
        "required_fields":["opened","closed","region","kind","state","old_mark"],
        "field_types":dict.fromkeys(["opened","closed","region","kind","state","old_mark"],"keyword"),
    }))
    m = {"id":"elapsed_audit","module":"elapsed_duration_audit","params":FIELDS}
    client = TestClient(api.app)
    url = "/api/profiles/audit/metrics"
    resp = client.post(url, json=m)
    assert resp.status_code == 201, resp.text
    stored = json.loads(path.read_text())["metrics"][0]
    assert stored == {"id":m["id"],"module":m["module"],**FIELDS}
    before = path.read_bytes()
    resp = client.post(url,json={**m,"expected_metric":json.dumps(stored),
                                "params":{"duration_slot_hours":7}})
    assert resp.status_code == 400 and path.read_bytes() == before
    schema = module_schema(m["module"])
    assert not schema["requires_llm"] and "cross_rows" in schema["result_schema"]["rowSets"]
    body = Module().build_query(MetricDefinition(id=m["id"],module=m["module"],params=FIELDS), {"query":{"term":{"month":"202603"}}})
    assert body["query"] == {"term":{"month":"202603"}} and body["__scroll__"]
    assert set(body["_source"]) == {"opened","closed","region","kind","state","old_mark"}


def test_dotted_source_fields_and_human_weekday_labels():
    rec = {"_source":{"nested":{"begin":"2026-03-08T00:00:00","end":"2026-03-09T00:00:01"},"state":2}}
    out = run([rec],duration_start_field="nested.begin",duration_end_field="nested.end")
    assert out["duration_totals"]["overdue"] == 1
    assert out["weekday_rows"][0]["key"] == 7 and out["weekday_rows"][0]["label"] == "周日"
    assert out["cross_rows"][0]["weekday_label"] == "周日"


def test_schema_preview_uses_only_the_offline_synthetic_rows(monkeypatch):
    import socket

    from terminator.api.schema_samples import _build_cached, from_schema

    def forbidden(*args, **kwargs):
        pytest.fail("示例不能连接外部服务")

    monkeypatch.setattr(socket.socket,"connect",forbidden)
    _build_cached.cache_clear()
    metric = {"id":"audit_demo_729","module":"elapsed_duration_audit","duration_start_field":"opened",
              "duration_end_field":"closed"}
    config = {"data":{"target_month":"202603","date_field":"opened","month_field":"data_month",
                      "field_types":{"opened":"datetime","closed":"datetime","data_month":"keyword"}},
              "metrics":{"metrics":[metric]}}
    result = from_schema(config, [metric])["audit_demo_729"]
    assert result["duration_totals"]["total"] == 12
    assert result["month_rows"][0]["key"] == "2026-03"
    assert sum(row["total"] for row in result["cross_rows"]) == 12
