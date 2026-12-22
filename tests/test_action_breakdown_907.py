"""Executable #907 synthetic profile and formal product assertions."""
from collections import Counter
from contextlib import closing
from pathlib import Path

import pytest

from scripts.seed_typed_workbooks_889 import columns, profile, section, write_bundle, write_csv
from terminator.analysis.metrics.result_contract import composition_fields, describe
from terminator.analysis.metrics.standalone import governance_actions as actions
from terminator.analysis.portable import AnalysisSpec
from terminator.analysis.portable.query import bind
from terminator.analysis.portable.statistics import exact_stream
from tests.test_synthetic_inspection_857 import client_in, import_zip, upload_batch
from tests.test_typed_workbooks_889 import formal, save_metrics, word_table

NAME = "actions_907"
ROWS = [
    (1, "01", "Blue", "校准"), (2, "02", "Gold", "校准"),
    (3, "01", "Blue", "检查"), (4, "01", "Gold", "检查"), (5, "02", "Blue", "检查"),
    (6, "01", "Grey", "记录"), (7, "01", "Grey", "记录"),
]
TITLE = "双窗口覆盖"
SUMMARY = "分母和证据"
FIELDS = {"day": "date", "serial": "integer", **dict.fromkeys(
    ("device", "period", "station", "tag", "note", "business"), "keyword")}
NUMBERS = ("covered", "assigned", "coverage_denominator", "whole_groups", "whole_members", "whole_extra",
           "window_groups", "window_members", "window_extra", "scenario_reduction", "actual_reduction")


def choice(*, basis="whole", reverse=False, physical=False):
    specs = [
        {"key": "calibrate", "label": "校准先选", "fraction": .5, "priority": 2 if reverse else 1,
         "condition": {"field": "note", "op": "contains", "value": "校准"}, "basis": basis},
        {"key": "colors", "label": "颜色集合", "fraction": .5, "priority": 1 if reverse else 2,
         "condition": {"field": "tag", "op": "in", "value": ["Blue", "Gold"]}, "basis": basis},
    ]
    return {"module": "action_plan", "id": "actions", "governance_assignment": "first",
            actions.BREAKDOWN: True, "governance_repeat_fields": ["station", "device", "note"],
            "governance_window_field": "period", "governance_actions": specs,
            **({actions.IDENTITY: "physical"} if physical else {"governance_record_field": "serial"})}


def recipe(**kwargs):
    titles = ("独立候选", "互斥选入", "覆盖分母", "全期重复组", "全期涉及", "全期留一",
              "月内重复组", "月内涉及", "月内留一", "情景推算", "已核实减少")
    cols = columns(("key", "动作键"), *zip(NUMBERS, titles))
    summary = columns(("total", "行总数"), ("overlap_rows", "交集"), ("unassigned", "其余"),
                      ("unknown_selector_rows", "条件缺值"), ("identity_mode", "身份口径"),
                      ("assignment_state", "分流状态"), ("receipt_state", "回执状态"))
    formula = {"id": "same_delta", "module": "row_formula", "inputs": {"source": "actions"},
               "formula_result_rows": actions.BUCKETS, "formula_result_grain": ["key"], "formula_result_unit": "条",
               "formula_expression": "a-b", "formula_bindings": ["a=whole_extra", "b=window_extra"]}
    derived = columns(("key", "动作键"), ("formula_value", "差额"))
    return profile("合成集合动作核对", FIELDS, [choice(**kwargs), formula], {
        "actions": {"metric": "actions", "sheets": [
            {"sheet_name": TITLE, "rows": actions.BUCKETS, "columns": cols, "limit": 20},
            {"sheet_name": SUMMARY, "rows": "summaryRows", "columns": summary, "limit": 20},
        ]}, "delta": {"metric": "same_delta", "sheets": [
            {"sheet_name": "独立公式", "rows": "rows", "columns": derived, "limit": 20},
        ]},
    }, [section(TITLE, "actions", actions.BUCKETS, cols), section(SUMMARY, "actions", "summaryRows", summary)])


def fixtures(base):
    base.mkdir(parents=True, exist_ok=True)
    write_bundle(base/f"{NAME}.zip", recipe())
    def write(name, rows):
        write_csv(base/name, list(FIELDS), [(f"2026-{month}-01", serial, "设备1", month, "甲站", tag, note,
                                            "相同业务号") for serial, month, tag, note in rows])
    write("source.csv", ROWS)
    write("missing.csv", [*ROWS[:6], (7, "01", "", "记录")])
    write("duplicate.csv", [*ROWS, (7, "01", "Grey", "记录")])
    return base


def reference(rows=ROWS, *, reverse=False, basis="whole", physical=False):
    candidates = Counter()
    assigned = {"calibrate": [], "colors": [], "_other": []}
    overlap = 0
    for _, period, tag, note in rows:
        matches = (["calibrate"] if "校准" in note else []) + (["colors"] if tag in {"Blue", "Gold"} else [])
        candidates.update(matches if matches else ["_other"])
        overlap += len(matches) == 2
        assigned[matches[-1 if reverse else 0] if matches else "_other"].append((period, note))
    def repeated(keys):
        repeat = [n for n in Counter(keys).values() if n > 1]
        return (len(repeat), sum(repeat), sum(repeat) - len(repeat))
    got = {}
    for key, members in assigned.items():
        whole = repeated(note for _, note in members)
        window = repeated(members)
        predicted = (whole if basis == "whole" else window)[2] * .5
        got[key] = (candidates[key], len(members), len(rows), *whole, *window,
                    None if key == "_other" or physical else predicted, None)
    return got, (len(rows), overlap, candidates["_other"], 0, "physical" if physical else "unique", "first", "未接入")


def verify(book, doc, *, rows=ROWS, basis="whole", reverse=False, physical=False):
    expected, summary = reference(rows, basis=basis, reverse=reverse, physical=physical)
    assert {r[0]: r[1:] for r in list(book[TITLE].values)[1:]} == expected
    assert list(book[SUMMARY].values)[1] == summary
    assert {r[0]: r[1] for r in list(book["独立公式"].values)[1:]} == {
        key: row[5]-row[8] for key, row in expected.items()}
    assert book[TITLE]["D2"].data_type == "n"
    seen = word_table(doc, "全期重复组")
    assert any(row[0] == "calibrate" and tuple(int(v) for v in row[1:10]) == expected["calibrate"][:9]
               for row in seen)
    assert any(row[0] == "colors" and tuple(int(v) for v in row[1:10]) == expected["colors"][:9]
               for row in seen)
    assert any(row[0] == "_other" and row[10] in ("", "—") for row in seen)
    assert not any("相同业务号" in v for row in seen for v in row)


def test_formal_excel_and_word_with_set_windows_and_both_scenario_bases(tmp_path, monkeypatch):
    files = fixtures(tmp_path/"sample")
    api = f"/api/profiles/{NAME}"
    with client_in(tmp_path, monkeypatch) as client:
        import_zip(client, files/f"{NAME}.zip")
        upload_batch(client, api, files/"source.csv")
        target, _ = reference()
        assert target["calibrate"] == (2,2,7,1,2,1,0,0,0,.5,None)
        assert target["colors"] == (5,3,7,1,3,2,1,2,1,1,None)
        assert target["_other"] == (2,2,7,1,2,1,1,2,1,None,None)
        for basis, reverse, physical in (("whole", False, False), ("window", False, False),
                                         ("whole", True, False), ("whole", False, True)):
            save_metrics(client, api, recipe(basis=basis, reverse=reverse, physical=physical)["metrics"]["metrics"])
            book, doc = formal(client, api, tmp_path/f"{basis}-{reverse}-{physical}")
            with closing(book):
                verify(book, doc, basis=basis, reverse=reverse, physical=physical)

        save_metrics(client, api, recipe()["metrics"]["metrics"])
        upload = lambda name: client.post(api+"/import?recreate=true", files={
            "file": (name, (files/name).read_bytes())}).raise_for_status()
        upload("missing.csv")
        book, _ = formal(client, api, tmp_path/"missing-selector")
        with closing(book):
            assert list(book[SUMMARY].values)[1] == (7, 2, None, 1, "unique", "missing_flags", "未接入")
            assert all(r[2] is None and r[4] is None and r[10] is None for r in list(book[TITLE].values)[1:])
            assert len(list(book["独立公式"].values)) == 1

        upload("duplicate.csv")
        preview = client.post("/api/metrics/preview", json={"profile": NAME, "metric": choice()})
        assert preview.status_code == 400 and "重复行标识" in preview.json()["detail"]


def test_only_measure_sets_and_verified_numeric_composition():
    cfg = actions.configuration(choice())
    spec = actions.analysis(cfg)
    query = bind(spec, {"data_profile": {"field_types": FIELDS}})
    assert exact_stream(query)
    complement = next(m.where for m in spec.measures if m.key == "remainder")
    assert any(c.op == "not_in" and c.value == ["Blue", "Gold"] for c in complement)
    with pytest.raises(ValueError, match="授权筛选"):
        AnalysisSpec(measures=spec.measures, filters=complement[-1:])
    shape = composition_fields(describe("action_plan", choice()), actions.BUCKETS)
    assert shape["key"]["group"] and shape["whole_groups"]["unit"] == "组"
    assert shape["window_members"]["unit"] == "条"
    assert "label" not in shape and "evidence" not in shape
    assert not composition_fields(describe("action_plan", {**choice(), actions.BREAKDOWN: False}), actions.BUCKETS)
    with pytest.raises(ValueError, match="不能声称"):
        actions.configuration({**choice(physical=True), "governance_receipt_action_field": "contact"})


def test_missing_window_key_is_not_a_zero_or_an_incomplete_scan():
    from terminator.analysis.portable.statistics import columns as fields_in, compute_exact

    config = actions.configuration(choice())
    query = bind(actions.analysis(config), {"data_profile": {"field_types": FIELDS}})
    facts = [dict(serial=i, period=month, tag=tag, note=note, station="甲站", device="设备1")
             for i, month, tag, note in [*ROWS, (8, None, "Blue", "检查")]]
    stream = [((), tuple(fact[k] for k in fields_in(query)), 1) for fact in facts]
    observed = compute_exact(query, "actions", iter(stream), "fixture")
    settled = actions.normalize(observed, config)
    colors = next(r for r in settled[actions.BUCKETS] if r["key"] == "colors")
    assert (colors["whole_extra"], colors["excluded_whole_keys"], colors["scenario_reduction"]) == (3, 0, 1.5)
    assert (colors["window_groups"], colors["window_members"], colors["window_extra"]) == (None, None, None)
    assert colors["eligible_window"] == 3 and colors["excluded_window_keys"] == 1
    assert settled["rowset_coverage"][actions.BUCKETS] == "complete"
    with pytest.raises(ValueError, match="没有完整结果"):
        actions.normalize({**observed, "complete": False}, config)


if __name__ == "__main__":
    import sys
    fixtures(Path(sys.argv[1]))
