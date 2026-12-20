from pathlib import Path

import pytest

from terminator.analysis.metrics.execution import execute_metrics, inspect_metric_work
from terminator.analysis.metrics.standalone.group_ranking import check_result_rank_binding, rank_saved_rows
from terminator.data import dataset


AGGREGATE = {
    "id": "monthly_facts", "module": "aggregate",
    "dimensions": [{"key": "month", "field": "month"}, {"key": "region", "field": "region"}],
    "measures": [{"key": "records", "op": "count", "unit": "条"},
                 {"key": "weight", "op": "sum", "field": "weight"}],
}
RANK = {"rank_result_rows": "items", "rank_result_groups": ["month"],
        "rank_result_object": "region", "rank_result_value": "records"}
BOARD = {"id": "monthly_board", "module": "within_group_rank", "inputs": {"source": "monthly_facts"}, **RANK}


def test_saved_group_rank_is_derived_from_one_real_duckdb_aggregate(tmp_path: Path):
    profile = tmp_path / "profiles" / "ranking"
    profile.mkdir(parents=True)
    types = {"rid": "keyword", "month": "keyword", "region": "keyword", "weight": "integer"}
    data = {"engine": "duckdb", "adapter": "field_pool", "dataset_id": dataset.new_id(),
            "identity_fields": ["rid"], "required_fields": list(types), "field_types": types}
    csv = tmp_path / "facts.csv"
    csv.write_text("rid,month,region,weight\na,2026-01,北,0\nb,2026-01,北,0\nc,2026-01,南,1\n"
                   "d,2026-02,北,1\ne,2026-02,南,1\n", encoding="utf-8")
    dataset.import_local(profile, data, csv, replace=False, expected=0)
    context = {"data_profile": data, "profile_path": str(profile)}
    definitions = [AGGREGATE, BOARD]
    plan = inspect_metric_work(None, ("monthly_board",), definitions, context)
    assert [(item["metric"], item["work"]) for item in plan] == [
        ("monthly_facts", "query"), ("monthly_board", "derive")]
    board = execute_metrics(None, ("monthly_board",), definitions, context)["monthly_board"]
    assert [(row["group"], row["key"], row["rank"], row["value"]) for row in board["ranking"]] == [
        ("2026-01", "北", 1, 2), ("2026-01", "南", 2, 1),
        ("2026-02", "北", 1, 1), ("2026-02", "南", 1, 1)]


def test_rank_rejects_missing_grain_private_column_duplicate_rows_and_partial_coverage():
    with pytest.raises(ValueError, match="全部粒度"):
        check_result_rank_binding({**BOARD, "rank_result_groups": []}, {"monthly_facts": AGGREGATE})
    with pytest.raises(ValueError, match="公开的数值"):
        check_result_rank_binding({**BOARD, "rank_result_value": "private"}, {"monthly_facts": AGGREGATE})
    a = {"month": "2026-01", "region": "001", "records": 0}
    partial = rank_saved_rows(RANK, {"items": [a], "complete": False})
    duplicate = rank_saved_rows(RANK, {"items": [a, a], "complete": True})
    assert partial["rows"] == duplicate["rows"] == []
    assert "完整" in partial["scope"] and "重复" in duplicate["scope"]
    null = {**a, "region": "002", "records": None}
    complete = rank_saved_rows(RANK, {"items": [null, a], "complete": True})
    assert complete["rows"] == [{"group": "2026-01", "key": "001", "rank": 1, "value": 0}]


def test_person_rate_and_two_periods_share_one_input_without_zero_denominator():
    from terminator.analysis.metrics.result_contract import composition_fields, describe
    from terminator.analysis.metrics.standalone.formulas import saved_formula_result
    from terminator.analysis.metrics.standalone.group_ranking import RankMovement, check_ranking_links
    from terminator.config.schema import MetricDefinition

    params = {"formula_result_rows":"items", "formula_result_grain":["month","region"],
              "formula_bindings":["n=records","p=people"], "formula_expression":"n/p", "formula_result_unit":"件/人"}
    input_rows = [
        {"month":"2026-01", "region":"北", "records":8, "people":4},
        {"month":"2026-01", "region":"南", "records":2, "people":4},
        {"month":"2026-01", "region":"西", "records":0, "people":2},
        {"month":"2026-01", "region":"缺", "records":4, "people":None},
        {"month":"2026-01", "region":"零", "records":4, "people":0},
        {"month":"2026-02", "region":"北", "records":8, "people":16},
        {"month":"2026-02", "region":"南", "records":2, "people":2},
    ]
    result = saved_formula_result(params, {"complete":True, "items":input_rows})
    assert [(row["formula_value"], "除数为零" in row["formula_state"]) for row in result["rows"]] == [
        (2, False), (.5, False), (0, False), (None, False), (None, True), (.5, False), (1, False)]
    fields = composition_fields(describe("row_formula", params), "rows")
    assert set(fields) == {"month","region","formula_value"} and fields["formula_value"]["unit"] == "件/人"
    source_rank = {**RANK, "rank_result_rows":"rows", "rank_result_value":"formula_value", "rank_result_period_key":"month"}
    current = {**source_rank, "rank_result_month":"2026-02"}
    previous = {**source_rank, "rank_result_month":"2026-01"}
    mv = {"inputs":{"current":"feb","previous":"jan"}}
    boards = {key: {"module":"within_group_rank", "inputs":{"source":"rates"}, **binding}
              for key,binding in (("feb",current),("jan",previous))}
    check_ranking_links(mv, boards)
    with pytest.raises(ValueError, match="同一完整上游"):
        check_ranking_links(mv, {**boards, "jan":{**boards["jan"],"inputs":{"source":"other"}}})
    normalized = {k: rank_saved_rows(params, result, "rates") for k,params in (("current",current),("previous",previous))}
    comparison = RankMovement().normalize(MetricDefinition("move","rank_movement",{}),{},{"metric_inputs":normalized})
    assert {(r["key"], r["previous_rank"], r["current_rank"]) for r in comparison["rows"]} == {
        ("北",1,2),("南",2,1),("西",3,None)}
    missing = rank_saved_rows({**source_rank, "rank_result_month":"2026-03"}, result, "rates")
    assert missing["status"] == "incomplete" and "缺期" in missing["scope"]


def test_save_validates_the_selected_result_not_the_raw_field_pool(tmp_path, monkeypatch):
    import importlib
    import json

    from fastapi.testclient import TestClient

    api = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(api, "PROFILES_DIR", tmp_path)
    profile = tmp_path / "ranking"
    profile.mkdir()
    for part, cfg in {
        "data": {"es_index": "synthetic-rank", "adapter": "field_pool", "required_fields": ["month","region","weight"],
                 "field_types": {"month":"keyword","region":"keyword","weight":"integer"}},
        "metrics": {"metrics":[AGGREGATE]},
        "report": {},
    }.items():
        (profile / f"{part}.json").write_text(json.dumps(cfg))
    formula = {"id":"rates","module":"row_formula","inputs":{"source":"monthly_facts"},"params":{
        "formula_result_rows":"items","formula_result_grain":["month","region"],"formula_bindings":["n=records","d=weight"],
        "formula_expression":"n/d","formula_result_unit":"件/人"}}
    with TestClient(api.app) as client:
        url="/api/profiles/ranking/metrics"
        denied = client.post(url, json={**formula, "params":{**formula["params"],"formula_bindings":["n=private","d=weight"]}})
        assert denied.status_code == 400 and "公开的数值" in denied.json()["detail"]
        created = client.post(url, json=formula)
        assert created.status_code == 201, created.text
        saved_rank = client.post(url,json={"id":"safe_rank","module":"within_group_rank","inputs":{"source":"rates"},
            "params":{**RANK,"rank_result_rows":"rows","rank_result_value":"formula_value"}})
        assert saved_rank.status_code == 201, saved_rank.text
    *_, saved = json.loads((profile / "metrics.json").read_text())["metrics"]
    assert saved["inputs"]=={"source":"rates"}


def test_the_two_saved_modes_never_fall_back_to_synthetic_rank_or_formula():
    from terminator.api.schema_sample_adapters import extension_result
    from terminator.config.schema import MetricDefinition

    for module in ("row_formula","within_group_rank"):
        definition = MetricDefinition("derived", module, inputs={"source":"demo"})
        value = extension_result(definition, {}, {"source":{"items":[]}}, [], {}, None, None, {})
        assert value is None
