from terminator.analysis.metrics.standalone.result_projection import project
from terminator.api.metric_plan import validate_metric_plan
from terminator.api.modules import module_schema


def test_actual_columns_are_projected_without_join_or_recalculation():
    x=project({"items":[dict(category="甲",n=3),dict(category="乙",n=2)]},"items","category","n")
    assert x["rows"]==[{"key":"甲","value":3},{"key":"乙","value":2}]
    assert x["complete"] and x["source_row_set"]=="items"
    changed=project({"items":[dict(category="甲",money=3)]},"items","category","n")
    assert changed["status"]=="incompatible" and "缺少列：n" in changed["reason"]
    text=project({"items":[dict(category="甲",n="3")]},"items","category","n")
    assert text["status"]=="incompatible"
    truncated=project({"items":[dict(category="甲",n=3)],"complete":False},"items","category","n")
    assert truncated["status"]=="partial" and not truncated["complete"] and truncated["rows"][0]["value"]==3


def test_plan_projection_depends_on_id_not_title_and_rejects_scalar_or_dangling_sources():
    upstream={"id":"cat","module":"aggregate","title":"旧标题","dimensions":[{"key":"category","field":"store"}],
              "measures":[{"key":"n","op":"count"}]}
    scalar={"id":"total","module":"aggregate","measures":[{"key":"n","op":"count"}]}
    projection={"id":"projected","module":"result_projection","inputs":{"source":"cat"},"row_set":"items",
                "key_column":"category","value_column":"n"}
    assert module_schema("result_projection")["upstream_inputs"]==["source"]
    assert validate_metric_plan([upstream,scalar,projection],{"store"},{"store":"keyword"})["ok"]
    assert validate_metric_plan([{**upstream,"title":"改名"},projection])["ok"]
    report=validate_metric_plan([scalar,{**projection,"inputs":{"source":"total"}}])
    assert not report["ok"] and any("标量" in f["hint"] for f in report["findings"])
    report=validate_metric_plan([projection])
    assert not report["ok"] and any("不存在" in f["hint"] for f in report["findings"])
    report=validate_metric_plan([upstream,{**projection,"value_column":"absent"}])
    assert not report["ok"] and any("absent" in f["hint"] for f in report["findings"])


def _quality_contract():
    from terminator.analysis.metrics.result_contract import describe

    source={"id":"q","module":"elapsed_duration_audit","duration_quality_axes":["@month","region"]}
    shape=describe(source["module"],source)
    fields=shape["rowSets"]["quality_detail_rows"]
    plan={"id":"many","module":"result_projection","inputs":{"source":"q"},"row_set":"quality_detail_rows",
          "projection_columns":[{"key":key,**fields[key]} for key in ("axis1","axis2","count","valid_duration")]}
    return source,plan


def test_declared_projection_uses_public_columns_and_rejects_weakened_grain_or_spoofed_units():
    from copy import deepcopy

    import pytest

    from terminator.analysis.metrics.standalone.result_projection import check_binding
    from terminator.analysis.metrics.result_contract import describe

    source,multi=_quality_contract()
    check_binding(multi,{"q":source})
    for update,text in (
        (lambda x: x["projection_columns"].pop(1), "全部粒度"),
        (lambda x: x["projection_columns"][-1].update(unit="%"), "单位"),
        (lambda x: x["projection_columns"][-1].update(key="sample_evidence"), "公开"),
        (lambda x: x.update(row_set="quality_low_score_rows"), "公开列"),
        (lambda x: x.update(row_set="quality_detail_rows.0"), "公开行集"),
    ):
        changed=deepcopy(multi)
        update(changed)
        with pytest.raises(ValueError,match=text):
            check_binding(changed,{"q":source})
    selected=describe("result_projection",multi)
    assert selected["composableColumns"]=={"rows":["axis1","axis2","count","valid_duration"]}
    again={"id":"again","module":"result_projection","inputs":{"source":"many"},"row_set":"rows",
           "projection_columns":[{"key":k,**selected["rowSets"]["rows"][k]} for k in ("axis1","axis2","valid_duration")]}
    check_binding(again,{"many":multi})
    assert describe("result_projection",again)["composableColumns"]=={"rows":["axis1","axis2","valid_duration"]}


def test_projection_preserves_runtime_coverage_and_refuses_missing_or_duplicate_grain():
    from terminator.analysis.metrics.standalone.result_projection import declared_columns, project_declared

    _,multi=_quality_contract()
    cols=declared_columns(multi)
    rows=[{"axis1":"2026-01","axis2":"北","count":3,"valid_duration":0,"hidden":"不可传递"},
          {"axis1":"2026-01","axis2":None,"count":2,"valid_duration":2}]
    for coverage, expected in (("complete", ("ok",True)), ("limited", ("partial",False)), ("unknown", ("unknown",None))):
        src={"quality_detail_rows":rows,"rowset_coverage":{"quality_detail_rows":coverage},"engine":"elasticsearch"}
        x=project_declared(src,"quality_detail_rows",cols,"q",{"start_date":"2026-01-08","target_month":"202601"})
        assert (x["status"],x["complete"])==expected and x["rowset_coverage"]=={"rows":coverage}
        assert x["source_scope"]=={"month":"202601","start_date":"2026-01-08","engine":"elasticsearch"}
        assert x["rows"][0]=={"axis1":"2026-01","axis2":"北","count":3,"valid_duration":0}
        assert x["rows"][1]["axis2"] is None
        carried=project_declared(x,"rows",cols,"first",{})
        assert carried["source_scope"]==x["source_scope"]
        assert (carried["status"],carried["complete"],carried["rowset_coverage"])==(*expected,{"rows":coverage})
    blank=project_declared({"quality_detail_rows":[],"rowset_coverage":{"quality_detail_rows":"complete"}},
                           "quality_detail_rows",cols,"q",{})
    assert blank["status"]=="empty" and blank["complete"] is True
    for bad,why in ((rows+rows,"粒度重复"),([{"axis1":"2026-01","axis2":None,"count":1}],"缺少已声明列"),
                    ([{**rows[0],"count":"1"}],"不符合声明")):
        result=project_declared({"quality_detail_rows":bad},"quality_detail_rows",cols,"q",{})
        assert result["status"]=="incompatible" and why in result["reason"] and not result["rows"]



def test_native_quality_requires_exact_rowset_proof_in_preview_and_projection():
    from terminator.analysis.metrics.result_contract import composition_coverage, describe
    from terminator.analysis.metrics.standalone.result_projection import declared_columns, project_declared

    source, multi = _quality_contract()
    cols = declared_columns(multi)
    row_set = "quality_detail_rows"
    rows = [{"axis1": "2026-01", "axis2": None, "count": 1, "valid_duration": 0}]
    legacy = {row_set: rows, "complete": True}
    exact = {row_set: rows, "rowset_coverage": {row_set: "complete"}}
    for raw, status in ((legacy, "unknown"), (exact, "complete"),
                        ({**exact, "truncated": True}, "limited"),
                        ({**exact, "rowset_coverage": {row_set: "denied"}}, "unavailable")):
        assert describe(source["module"], source, raw)["compositionCoverage"][row_set] == status
        result = project_declared(raw, row_set, cols, "q", {})
        assert result["rowset_coverage"] == {"rows": status}
        assert describe("result_projection", multi, result)["compositionCoverage"] == {"rows": status}
        assert project_declared(result, "rows", cols, "many", {})["rowset_coverage"] == {"rows": status}
    assert composition_coverage(legacy, "items") == "complete"


def test_projection_and_narrowing_keep_only_selected_units_in_real_key_join():
    import pytest

    from terminator.analysis.metrics.result_contract import describe
    from terminator.analysis.metrics.standalone.result_key_join import align, check_binding as check_join, mark_native_exact, parse
    from terminator.analysis.metrics.standalone.result_projection import check_binding, declared_columns, project_declared
    from terminator.config.schema import MetricDefinition

    source, projection = _quality_contract()
    source_fields = describe(source["module"], source)["rowSets"]["quality_detail_rows"]
    projection["projection_columns"].append({"key": "overdue_pct", **source_fields["overdue_pct"]})
    ids = {"q": source, "many": projection}
    check_binding(projection, ids)
    native = mark_native_exact(MetricDefinition("q", source["module"], params={"duration_quality_axes": ["@month", "region"]}), {
        "quality_detail_rows": [
            {"axis1": "2026-01", "axis2": "北", "count": 2, "valid_duration": 0, "overdue_pct": None, "internal": "hidden"},
            {"axis1": "2026-02", "axis2": "南", "count": 1, "valid_duration": 1, "overdue_pct": 0, "internal": "hidden"},
        ],
        "units": {"count": "must not override the declared unit", "internal": "should not be relayed"},
    }, 3)
    assert native["rowset_coverage"] == {"quality_detail_rows": "complete"}
    assert native["_join_units"]["quality_detail_rows"]["count"] == "条"
    first = project_declared(native, "quality_detail_rows", declared_columns(projection), "q", {})
    narrower = {"id": "second", "module": "result_projection", "inputs": {"source": "many"}, "row_set": "rows",
                "projection_columns": [entry for entry in projection["projection_columns"] if entry["key"] != "count"]}
    check_binding(narrower, ids)
    second = project_declared(first, "rows", declared_columns(narrower), "many", {})
    orders = {"id": "orders", "module": "aggregate",
              "dimensions": [{"key": "month", "field": "day", "grain": "month"}, {"key": "region", "field": "region"}],
              "measures": [{"key": "received", "field": "quantity", "op": "sum", "unit": "件"}]}
    ids.update(second=narrower, orders=orders)
    left = {"complete": True, "units": {"received": "件"}, "items": [
        {"month": "2026-01", "region": "北", "received": 0},
        {"month": "2026-02", "region": "南", "received": 5},
    ]}
    join = {"id": "join", "module": "result_key_join", "inputs": {"left": "orders", "right": "many"},
            "join_keys": ["month", "region"], "join_left_rows": "items", "join_left_keys": ["month", "region"],
            "join_right_rows": "rows", "join_right_keys": ["axis1", "axis2"],
            "join_left_columns": ["received=received"],
            "join_right_columns": ["count=observed", "valid_duration=denominator", "overdue_pct=late_pct"]}
    check_join(join, ids)
    wide = align(parse(join), {"left": left, "right": first})
    assert wide["units"] == {"received": "件", "observed": "条", "denominator": "条", "late_pct": "%"}
    assert first["units"] == {"count": "条", "valid_duration": "条", "overdue_pct": "%"}
    assert wide["rows"][0] == {"month": "2026-01", "region": "北", "received": 0, "observed": 2,
                              "denominator": 0, "late_pct": None, "join_state": "matched"}
    slim_join = {**join, "inputs": {"left": "orders", "right": "second"},
                 "join_right_columns": ["valid_duration=denominator", "overdue_pct=late_pct"]}
    check_join(slim_join, ids)
    slim = align(parse(slim_join), {"left": left, "right": second})
    assert slim["units"] == {"received": "件", "denominator": "条", "late_pct": "%"}
    assert second["units"] == {"valid_duration": "条", "overdue_pct": "%"}
    assert not {"count", "internal"} & second["rows"][0].keys()
    assert slim["rows"][0]["late_pct"] is None and slim["rows"][1]["late_pct"] == 0
    assert describe("result_key_join", slim_join, slim)["rowSets"]["rows"]["denominator"]["unit"] == "条"
    with pytest.raises(ValueError, match="已公开"):
        check_join({**slim_join, "join_right_columns": ["count=observed"]}, ids)


def test_legacy_picker_cannot_relay_a_new_display_only_column(monkeypatch):
    import pytest
    from terminator.analysis.metrics.standalone import result_projection

    shape = {
        "status":"declared", "rowSets":{"rows":{"axis":{"type":"scalar"}, "total":{"type":"integer"},
                                                 "join_state":{"type":"string"}}},
        "composableRowSets":["rows"], "composableColumns":{"rows":["axis","total"]},
    }
    monkeypatch.setattr(result_projection, "describe", lambda *args: shape)
    selection={"id":"p","module":"result_projection","inputs":{"source":"join"},"row_set":"rows",
               "key_column":"axis","value_column":"total"}
    result_projection.check_binding(selection,{"join":{"id":"join","module":"result_key_join"}})
    selection["key_column"]="join_state"
    with pytest.raises(ValueError,match=r"rows\[\].join_state"):
        result_projection.check_binding(selection,{"join":{"id":"join","module":"result_key_join"}})


def test_real_save_route_decodes_only_the_projection_json_and_preserves_legacy(tmp_path, monkeypatch):
    import importlib
    import json

    from fastapi.testclient import TestClient

    from terminator.analysis.metrics.result_contract import describe

    api=importlib.import_module("terminator.api.app")
    monkeypatch.setattr(api,"PROFILES_DIR",tmp_path)
    directory=tmp_path/"projection"
    directory.mkdir()
    upstream={"id":"source","module":"aggregate","dimensions":[{"key":"category","field":"region"}],
              "measures":[{"key":"total","op":"count","unit":"条"}]}
    for name,content in {
        "data":{"es_index":"projection-synthetic","adapter":"field_pool","required_fields":["region"],
                "field_types":{"region":"keyword"}},
        "metrics":{"metrics":[upstream]},
        "report":{},
    }.items():
        (directory/f"{name}.json").write_text(json.dumps(content))
    path=directory/"metrics.json"
    original=path.read_bytes()
    fields=describe("aggregate",upstream)["rowSets"]["items"]
    columns=[{"key":key,**spec} for key,spec in fields.items()]
    body={"id":"picked","module":"result_projection","inputs":{"source":"source"},
          "params":{"row_set":"items","projection_columns":json.dumps(columns,ensure_ascii=False)}}
    with TestClient(api.app) as client:
        url="/api/profiles/projection/metrics"
        for bad,hint in (
            ("{", "有效的 JSON"),
            (" "*65537, "不超过 65536"),
            ('[{"key":"total","key":"other"}]', "重复使用属性"),
            (json.dumps([columns[0]]*33), "2–32"),
            (json.dumps([columns[0],{**columns[1],"hint":"extra"}]), "类型、单位"),
            (json.dumps([columns[0],{**columns[1],"unit":"%"}]), "已变化"),
        ):
            response=client.post(url,json={**body,"params":{**body["params"],"projection_columns":bad}})
            assert (response.status_code, hint in response.json()["detail"])==(400, True),response.text
            assert path.read_bytes()==original
        response=client.post(url,json=body)
        assert response.status_code==201,response.text
        response=client.post(url,json={**body,"id":"legacy","params":{
            "row_set":"items","key_column":"category","value_column":"total"}})
        assert response.status_code==201,response.text
    base,modern,legacy=json.loads(path.read_text())["metrics"]
    assert base==upstream and modern["projection_columns"]==columns
    assert legacy["key_column"]=="category" and legacy["value_column"]=="total" and "projection_columns" not in legacy
