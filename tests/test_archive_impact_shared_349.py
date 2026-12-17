from terminator.api.report_reading import comparable_store_complaints


def test_comparable_stores_exclude_cancel_and_dedupe_exact_store_object_keys():
    fields = {"cancelled":"取消","flagged":"是"}
    totals = {"denominator":3,"numerator":1}
    def row(order,store,flag="否",status="有效"):
        return {"order_id":order,"store_name":store,"complaint_flag":flag,"order_status":status}
    prior = [row("1","滨江","是"),row("1","滨江","是"),row("2","滨江"),row("3","松桥"),
             row("deleted","松桥","是","取消")]
    current = [row("3","滨江"),row("2","滨江"),row("1","松桥","是")]
    compare = lambda before,after:comparable_store_complaints(before,after,fields,fields,totals,totals)
    assert compare(prior,current)==[("松桥",0,1),("滨江",1,0)]
    # A changed displayed store key isn't silently a zero or matched by order.
    assert compare(prior,[{**line,"store_name":"新滨江"} if line["store_name"]=="滨江" else line for line in current])==[]
    # Globally the order may be valid, but the store observation is ambiguous.
    assert compare(prior,current+[row("1","滨江","是")])==[]
    # Totals must still agree with the exact confirmed order trial.
    assert compare(prior,current+[row("4","滨江","是")])==[]


def test_confirmed_handoff_trend_projects_at_most_one_old_point_and_live_wins(tmp_path,monkeypatch):
    import hashlib
    from types import SimpleNamespace
    from terminator.analysis.metrics._registry import metric_module
    from terminator.analysis.metrics.result_contract import describe
    from terminator.analysis.metrics.standalone.archive_rollforward_series import METRIC, SOURCE, handoff_anchor
    from terminator.analysis.portable.runtime import local_support
    from terminator.config import profile
    from terminator.data.query_scope import query_context

    module=metric_module(METRIC)
    assert {"group","base","converted","pct","state"}<=describe(METRIC)["rowSets"]["groupRows"].keys()
    definition=SimpleNamespace(inputs={"source":SOURCE})
    local_support(METRIC,definition.inputs,module)
    origin="d"*32
    path=tmp_path/("history_"+hashlib.sha256(origin.encode()).hexdigest()[:16])
    data={"engine":"duckdb","history_origin":origin,"date_field":"order_date","dataset_id":"synthetic","row_filters":[
        {"field":"order_status","op":"ne","value":"取消"}]}
    live_definition={"id":SOURCE,"module":"object_conversion","conversion_month_field":"order_date",
                     "conversion_object_field":"order_id","base_op":"ne","base_field":"order_status","base_value":"取消",
                     "conversion_op":"eq","conversion_field":"complaint_flag","conversion_value":"是"}
    data.update(handoff_anchor(data,live_definition,{"prior_month":"2026-05","current_month":"2026-06","base":10000,"converted":273}))
    monkeypatch.setattr(profile,"load_profile",lambda _:{"metrics":{"metrics":[live_definition]}})
    def row(month,converted,base=10000):
        return {"group":month,"scopeType":"组内","base":base,"converted":converted,"pct":converted/100,"state":"可算"}
    def run(rows,*,context_patch=None,source_patch=None,profile_patch=None):
        context={"profile_path":str(path),"data_profile":{**data,**(profile_patch or {})},"query":{"match_all":{}},
                 "metric_inputs":{"source":{"status":"ok","scopeSeries":True,"groupRows":rows,**(source_patch or {})}},
                 **(context_patch or {})}
        return module.normalize(definition,{},context)
    def points(view):return [(r["group"],r["pct"]) for r in view["groupRows"]]
    start=run([row("2026-06",231)])
    assert points(start)==[("2026-05",2.73),("2026-06",2.31)] and "上期对照" in start["history_note"]
    corrected=run([row("2026-06",250),row("2026-06",250)])
    assert points(corrected)==[("2026-05",2.73),("2026-06",2.50)]
    assert corrected==run([row("2026-06",250)]) and corrected["groupRows"][0]["state"]=="上期已确认对照"
    assert points(run([row("2026-05",271),row("2026-06",250)]))==[("2026-05",2.71),("2026-06",2.50)]
    assert points(run([row("2026-06",250)],context_patch=query_context("2026-06-01","2026-06-30",data,"")))==points(corrected)
    for variant in (
        run([row("2026-06",250)],context_patch={"profile_path":str(tmp_path/"some-other-profile")}),
        run([row("2026-06",250)],context_patch=query_context("2026-06-10","2026-06-30",data,"")),
        run([row("2026-06",250)],profile_patch={"row_filters":[{"field":"store_name","op":"eq","value":"滨江店"}]}),
        run([row("2026-06",250)],profile_patch={"history_verified_trend":None}),
        run([row("2026-06",250)],profile_patch={"history_verified_trend":{**data["history_verified_trend"],"prior_month":"2026-08"}}),
    ):
        assert points(variant)==[("2026-06",2.50)] and any(token in variant["history_note"] for token in ("未","不","无效"))
    assert points(run([row("2026-07",250)]))==[("2026-07",2.50)]
    assert points(run([row("2026-06",250)],source_patch={"status":"incomplete"}))==[]
    live_definition["conversion_value"]="更换试算口径"
    assert points(run([row("2026-06",250)]))==[("2026-06",2.50)]
