from copy import deepcopy
from pathlib import Path

import pytest

from terminator.analysis.metrics.execution import execute_metrics
from terminator.analysis.metrics.result_contract import composition_fields, describe
from terminator.config.schema import MetricDefinition
from terminator.data import auxiliary_evidence as store
from terminator.data.query_scope import query_context
from terminator.analysis.metrics.standalone.auxiliary_evidence import Module
from terminator.analysis.metrics.standalone.history_compare import Module as History


DATA = {"es_index": "synthetic-801"}
FIELDS = ["period", "region", "people"]
ROWS = [
    {"period": "2026-02", "region": "001", "people": "0"},
    {"period": "2026-02", "region": "002", "people": "5"},
    {"period": "2026-02", "region": "003", "people": ""},
    {"period": "2026-03", "region": "002", "people": "7"},
]


@pytest.fixture
def profile(tmp_path):
    profile = tmp_path / "profiles" / "case"
    profile.mkdir(parents=True)
    return profile


def save(profile, mode, rows, fields, source=None, *, data=DATA):
    payload, receipt = store.prepare(data, mode=mode, title="合成业务资料", fields=fields, rows=rows,
                                     source=source.source if source else None, expected=source.version if source else 0)
    return store.publish(profile, data, payload, receipt["token"])


def ctx(profile, data=DATA, **extras):
    return {**query_context(None, None, data, data["es_index"]), "profile_path": str(profile),
            "data_profile": data, **extras}


def item(snap, **params):
    return {"id": "staff", "module": "auxiliary_evidence", "evidence_mode": snap.mode,
            "evidence_source": snap.source, **params}


def test_staff_complete_contract_and_reopen(profile):
    staff = save(profile, "personnel", ROWS, FIELDS)
    selected = item(staff)
    data = {**DATA, "target_month": "2026-02"}
    result = execute_metrics(None, ["staff"], [selected], ctx(profile, data), skip_llm=True)["staff"]
    assert [(row["region"], row["people"]) for row in result["rows"]] == [("001", 0), ("002", 5), ("003", None)]
    assert result["source_version"] == 1 and result["units"] == {"people": "人"}
    described = describe("auxiliary_evidence", selected, result)
    assert list(composition_fields(described, "rows")) == FIELDS
    assert described["compositionCoverage"] == {"rows": "complete"}
    assert "source_version" not in composition_fields(described, "rows")
    staff2 = save(profile, "personnel", [{**ROWS[-1], "people": "10"}], FIELDS, staff)
    frozen = store.freeze(profile, data, [selected, item(staff, evidence_version=1)])
    assert frozen[staff.source, None, "personnel"].version == 2 and staff2.version == 2
    assert frozen[staff.source, 1, "personnel"].rows[1]["people"] == 5
    result = execute_metrics(None, ["staff"], [selected], ctx(profile, data, auxiliary_evidence=frozen), skip_llm=True)
    assert result["staff"]["rows"] == [] and result["staff"]["status"] == "empty"
    assert result["staff"]["rowset_coverage"]["rows"] == "complete"
    pinned1 = item(staff, evidence_version=1)
    different = ctx(profile, {**data, "es_index": "unrelated"})
    assert execute_metrics(None, ["staff"], [pinned1], different, skip_llm=True)["staff"]["status"] == "missing_source"


def test_reject_changed_review_cross_scheme_and_partial_month(profile):
    payload, _ = store.prepare(DATA, mode="personnel", title="合成业务资料", fields=FIELDS, rows=ROWS)
    with pytest.raises(store.EvidenceChanged):
        store.publish(profile, DATA, payload, "another_receipt")
    staff = save(profile, "personnel", ROWS, FIELDS)
    copied_profile = profile.with_name("elsewhere")
    copied_profile.mkdir()
    with pytest.raises(store.EvidenceUnavailable):
        store.load(copied_profile, DATA, staff.source, 1, mode="personnel")
    with pytest.raises(store.EvidenceUnavailable, match="行级限制"):
        store.load(profile, {**DATA, "row_filters": [{"field":"region", "op":"eq", "value":"000"}]},
                   staff.source, 1, mode="personnel")
    result = execute_metrics(None, ["staff"], [item(staff)], ctx(profile, start_date="2026-02-14"), skip_llm=True)["staff"]
    assert result["status"] == "unavailable" and result["rows"] == []
    with pytest.raises(ValueError, match="本次|已更新"):
        clone = deepcopy(payload)
        # Idempotent repeated confirmation cannot create a fresh copy.
        store.publish(profile, DATA, clone, store.digest(clone))


def test_duplicate_key_strategy_preserves_source(profile):
    staff = save(profile, "personnel", ROWS, FIELDS)
    with pytest.raises(ValueError, match="业务键重复"):
        save(profile, "personnel", [ROWS[0], ROWS[0]], FIELDS, staff)
    with pytest.raises(ValueError, match="非负整数"):
        save(profile, "personnel", [dict(ROWS[0], people="-2")], FIELDS, staff)
    result = store.load(profile, DATA, staff.source, None, mode="personnel")
    assert result.version == 1 and len(result.rows) == len(ROWS)
    payload, review = store.prepare(DATA, mode="personnel", title="合成业务资料", fields=FIELDS,
                                    rows=[ROWS[0], ROWS[0]], duplicate="identical", source=staff.source, expected=1)
    assert review["duplicateRows"] == 1
    assert store.review_replacement(profile, DATA, payload, review)["missingKeys"] == 3


def test_history_same_phrase_rows_keep_independent_stable_keys(profile):
    fields = ["ref", "phrase", "province", "resolved"]
    rows = [{"ref": "old1", "phrase": "告警", "province": "001", "resolved": "待核"},
            {"ref": "old2", "phrase": "告警", "province": "002", "resolved": "已回执"}]
    snap = save(profile, "history", rows, fields)
    params = {"history_match_mode": "exact_label", "history_evidence_source": snap.source,
              "history_evidence_version": 1, "theme_field": "tag", "province_field": "region"}
    fact = MetricDefinition(id="h", module="history_compare", params=params)
    history = History()
    context = ctx(profile, auxiliary_evidence=store.freeze(profile, DATA, [{**params, "module": "history_compare"}]))
    q = history.build_query(fact, context)
    assert set(q["aggs"]["history_exact"]["filters"]["filters"]) == {"n0", "r0", "r1", "regional_union"}
    result = history.normalize(fact, {"hits":{"total":{"value":2,"relation":"eq"}}, "aggregations":{"history_exact":{
        "buckets": {k: {"doc_count": v} for k, v in {"n0":2, "r0":1, "r1":0, "regional_union":1}.items()}
    }}}, context)
    assert [(row["evidence_ref"], row["national_count"], row["regional_count"]) for row in result["exact_label_rows"]] == [
        ("old1", 2, 1), ("old2", 2, 0)]
    assert result["source_version"] == 1


def test_folder_receipt_and_classification_join_keep_facts_separate(profile):
    receipts = save(profile, "feedback", [
        {"period": "2026-02", "region": "001", "ref": "receipt-N", "state": "无反馈"},
        {"period": "2026-02", "region": "002", "ref": "receipt-S", "state": "待回复", "feedback": "已收合成反馈"},
    ], ["period", "region", "ref", "state", "feedback", "reply"])
    parsed = execute_metrics(None, ["staff"], [item(receipts)], ctx(profile), skip_llm=True)["staff"]
    assert [(r["region"],r["feedback_count"],r["pending"]) for r in parsed["receipt_rows"]] == [
        ("001",0,0), ("002",1,1)]
    assert "003" not in {r["region"] for r in parsed["receipt_rows"]}  # no receipt isn't observed zero

    classification = save(profile, "classification", [
        {"period":"2026-02","parent":"线路","child":"其它","definition":"线路的其他","aliases":"合成甲"},
        {"period":"2026-02","parent":"服务","child":"其它","definition":"服务的其他","aliases":"合成乙"},
        {"period":"2026-03","parent":"服务","child":"其它","definition":"仅适用三月"},
    ], ["period","parent","child","definition","aliases"])
    facts = {"id":"facts","module":"aggregate","dimensions":[{"key":k,"field":k} for k in ("month","parent","child")],
             "measures":[{"key":"n","op":"count","unit":"条"}]}
    conf = item(classification, inputs={"facts":"facts"}, evidence_fact_rows="items", evidence_fact_period="month",
                evidence_fact_parent="parent", evidence_fact_child="child", evidence_fact_value="n")
    def compute(rows, status="complete"):
        params={k:v for k,v in conf.items() if k not in ("id","module","inputs")}
        return Module().normalize(MetricDefinition(id="staff",module="auxiliary_evidence",inputs=conf["inputs"],params=params),
                                  {}, ctx(profile, evidence_definitions={"facts":facts}, metric_inputs={"facts":{
                                      "items":rows,"rowset_coverage":{"items":status},"units":{"n":"条"}}}))
    record=[{"month":"2026-02","parent":"线路","child":"其它","n":0},
            {"month":"2026-02","parent":"服务","child":"其它","n":7},
            {"month":"2026-03","parent":"未维护","child":"其它","n":1}]
    out=compute(record)
    assert [(r.get("definition"),r["fact_value"]) for r in out["rows"]] == [
        ("线路的其他",0), ("服务的其他",7), ("仅适用三月",None), (None,1)]
    assert out["units"]["fact_value"]=="条"
    assert all(row["fact_value"] is None for row in compute(record,"limited")["rows"])


def test_route_publishes_only_mapped_columns_and_keeps_previous_version(profile):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from terminator.api.auxiliary_evidence_routes import router
    import json

    (profile / "data.json").write_text(json.dumps(DATA))
    (profile / "metrics.json").write_text('{"metrics":[]}')
    (profile / "report.json").write_text('{"id":"test","title":"Test","chapters":[]}')
    app = FastAPI()
    app.include_router(router(profile.parent, lambda _: None))
    client = TestClient(app)
    url="/api/profiles/case/auxiliary-evidence"
    matrix=b"meta\nmonth,region,count,private\n2026-02,001,0,=never_retained\n"
    header=client.post(url+"/headers",data={"header_row":2},files={"file":("staff.csv",matrix)})
    assert header.status_code==200 and header.json()["headers"][-1]=="private", header.text
    choice={"mode":"personnel","title":"业务底表","mapping":{"period":"month","region":"region","people":"count"},
            "confirmed":True,"header_row":2}
    def version(choice, file, token=None):
        data={"selection":json.dumps(choice), **({"token":token} if token else {})}
        return client.post(url+"/version",data=data,files={"file":("staff.csv",file)})
    preview=version(choice,matrix)
    assert preview.status_code==200, preview.text
    assert client.get(url).json()["sources"]==[]
    checked=preview.json()["review"]["token"]
    assert version(choice,matrix.replace(b",0,",b",2,"),checked).status_code==409
    saved=version(choice,matrix,checked)
    assert saved.status_code==200, saved.text
    source=saved.json()["saved"]["id"]
    actual=client.get(url+f"/version/{source}/1?mode=personnel").json()
    assert actual=={"fields":["period","region","people"],"completeReceipts":False,"rows":[{"period":"2026-02","region":"001","people":0}]}
    assert b"never_retained" not in store.path_for(profile).read_bytes()


def test_locked_manual_and_model_suggestions_do_not_replace_facts(profile, monkeypatch):
    import json
    from terminator.llm_client import get_llm_client
    import terminator.llm_client as llm

    class SyntheticModel:
        is_available = True

        def chat(self, prompt, _instructions):
            self.payload = json.loads(prompt)
            return json.dumps([{"row":1,"hypothesis":"仅为待核假设","verify":"人工核对基线"}])

    model = SyntheticModel()
    monkeypatch.setattr(llm, "get_llm_client", lambda: model)
    assert get_llm_client is not llm.get_llm_client
    review = save(profile,"review",[
        {"period":"2026-02","kind":"文本","ref":"a","cause":"锁定原说明","locked":"是","evidence_ref":"过期证据"},
        {"period":"2026-02","kind":"文本","ref":"b","cause":"人工可编辑说明","locked":"否"},
        {"period":"2026-02","kind":"主题","ref":"c","cause":"只有文字来源","locked":"否"},
    ],["period","kind","ref","cause","locked","evidence_ref"])
    fact={"id":"actual","module":"aggregate","dimensions":[{"key":k,"field":k} for k in ("p","kind","ref")],
          "measures":[{"key":"value","op":"count","unit":"条"}]}
    rows=[{"p":"2026-02","kind":"文本","ref":"a","value":0},{"p":"2026-02","kind":"文本","ref":"b","value":2}]
    params={"evidence_mode":"review", "evidence_source":review.source, "evidence_fact_rows":"items",
            "evidence_fact_period":"p","evidence_fact_kind":"kind","evidence_fact_ref":"ref",
            "evidence_fact_value":"value","evidence_model":True}
    definition=MetricDefinition(id="staff",module="auxiliary_evidence",inputs={"facts":"actual"},params=params)
    context=ctx(profile,evidence_definitions={"actual":fact},metric_inputs={
        "facts":{"items":rows,"rowset_coverage":{"items":"complete"},"units":{"value":"条"}}})
    out=Module().normalize(definition,{},context)
    first, second, third=out["rows"]
    assert first["fact_value"]==0 and first["cause"]=="锁定原说明"
    assert first["evidence_state"]=="已锁定内容待重新核对" and first["model_hypothesis"] is None and first["model_verify"] is None
    assert second["cause"]=="人工可编辑说明" and second["model_hypothesis"]=="仅为待核假设"
    assert third["fact_value"] is None and third["model_hypothesis"] is None and third["model_verify"] is None
    assert model.payload==[{"row":1,"facts":{"value":2}}]
    monkeypatch.setattr(llm, "get_llm_client", lambda: None)
    omitted=Module().normalize(definition,{},ctx(profile,**{k:v for k,v in context.items()
        if k in ("evidence_definitions","metric_inputs")},skip_llm=True))
    assert omitted["rows"][1]["fact_value"]==2 and omitted["rows"][1]["model_hypothesis"] is None and omitted["rows"][1]["model_verify"] is None


def test_only_explicit_versioned_bindings_change_mock_boundary():
    from terminator.data.source import requires_real

    base={"data":DATA,"metrics":{"metrics":[{"module":"history_compare", "history_items":{"rows":[]}}]}}
    assert not requires_real(base)
    base["metrics"]["metrics"][0]["history_evidence_source"]="ev_"+"0"*32
    assert requires_real(base)
    base["metrics"]["metrics"]=[{"module":"auxiliary_evidence","evidence_mode":"personnel"}]
    assert requires_real(base)


def test_es_same_index_isolated_after_origin_path_or_principal_changes(profile, monkeypatch):
    from terminator.agent_core import TerminatorAgent
    import terminator.config.settings as settings

    class Runtime:
        es_index = "synthetic-801"
        es_url = "http://es.example.invalid:9200/prefix"
        es_user = "synthetic-reader"
        es_password = "fictional-secret-never-stored"

    runtime = Runtime()
    monkeypatch.setattr(settings, "get_settings", lambda: runtime)
    snap = save(profile, "personnel", ROWS, FIELDS)
    base = store.scope(DATA)
    assert store.load(profile, DATA, snap.source, 1, mode="personnel").rows[1]["people"] == 5
    payload = store.path_for(profile).read_bytes()
    assert all(s.encode() not in payload for s in ("fictional-secret-never-stored","synthetic-reader",runtime.es_url))
    runtime.es_password = "totally-different-fictional-secret"
    assert store.scope(DATA) == base
    for mutation,value in [("es_url","http://another.example.invalid:9200/prefix"),
                           ("es_url","http://es.example.invalid:9200/other-prefix"),
                           ("es_user","a-different-reader")]:
        previous = getattr(runtime, mutation)
        setattr(runtime, mutation, value)
        assert store.scope(DATA) != base
        with pytest.raises(store.EvidenceUnavailable):
            store.load(profile, DATA, snap.source, 1, mode="personnel")
        # A real execution context must not retrieve the version using a
        # previously authenticated identity at the same index name.
        agent = TerminatorAgent(runtime)
        envelope = agent._build_context(None,None,DATA)
        assert envelope["auxiliary_evidence_origin"] == store.connection_stamp(runtime)
        assert all(secret not in str(envelope) for secret in ("fictional-secret","another.example","different-reader"))
        assert store.freeze(profile, DATA, [item(snap)], origin=envelope["auxiliary_evidence_origin"])[
            snap.source,None,"personnel"] is None
        setattr(runtime, mutation, previous)
    assert store.scope(DATA) == base


def test_receipt_only_exposes_attested_counts_and_existing_join_leaves_missing_null(profile):
    from terminator.analysis.metrics.standalone.result_key_join import align, parse

    fields=["period","region","ref","state","feedback"]
    rows=[{"period":"2026-02","region":"001","ref":"known","state":"无反馈"},
          {"period":"2026-02","region":"002","ref":"seen","state":"待回复","feedback":"不参与组合"}]
    old=save(profile,"feedback",rows,fields)
    def result(snap, **params):
        definition=MetricDefinition(id="receipts",module="auxiliary_evidence",
                                    params={"evidence_mode":"feedback","evidence_source":snap.source,**params})
        return Module().normalize(definition,{},ctx(profile))
    partial=result(old)
    reported=describe("auxiliary_evidence", {"evidence_mode":"feedback"}, partial)
    assert reported["compositionCoverage"]["receipt_rows"]=="unknown"
    assert set(composition_fields(reported,"receipt_rows"))=={"period","region","feedback_count","receipts","pending"}
    assert not composition_fields(reported,"rows")  # descriptions never equal authorization
    payload, prepared=store.prepare(DATA,mode="feedback",title="合成业务资料",fields=fields,rows=rows,
                                     source=old.source,expected=1,complete_receipts=True)
    full=store.publish(profile,DATA,payload,prepared["token"])
    verified=result(full)
    left={"items":[{"period":"2026-02","region":key,"expected":1} for key in ("001","002","003")],
          "rowset_coverage":{"items":"complete"},"units":{"expected":"组"}}
    plan=parse({"join_keys":["period","region"],"join_left_rows":"items","join_right_rows":"receipt_rows",
                "join_left_keys":["period","region"],"join_right_keys":["period","region"],
                "join_left_columns":["expected=expected"],"join_right_columns":["feedback_count=feedback","receipts=receipts"]})
    with pytest.raises(ValueError, match="完整|覆盖"):
        align(plan,{"left":left,"right":partial},{"left":"expect","right":"receipts"})
    combined=align(plan,{"left":left,"right":verified},{"left":"expect","right":"receipts"})
    assert [(r["region"],r["feedback"],r["receipts"],r["join_state"]) for r in combined["rows"]] == [
        ("001",0,1,"matched"),("002",1,1,"matched"),("003",None,None,"left_only")]
    assert combined["units"]=={"expected":"组","feedback":"条","receipts":"条"}
    assert "不参与组合" not in str(combined)


def test_model_transport_failure_does_not_block_real_word_and_workbook(profile, monkeypatch):
    from docx import Document
    from openpyxl import load_workbook
    from terminator.agent_core import TerminatorAgent
    from terminator.api.profiles_io import write_profile
    from terminator.data import dataset
    import terminator.llm_client as llm

    class UnavailableModel:
        is_available = True
        calls = 0
        def chat(self, *args):
            self.calls += 1
            raise ImportError("synthetic model transport unavailable")

    model = UnavailableModel()
    monkeypatch.setattr(llm, "get_llm_client", lambda: model)
    fields = dict.fromkeys(("period", "kind", "ref"), "keyword")
    data = {"engine":"duckdb", "adapter":"field_pool", "dataset_id":dataset.new_id(),
            "field_types":fields, "required_fields":list(fields), "date_field":"day"}
    source = save(profile, "review", [{"period":"2026-02","kind":"主题","ref":"合成事项","cause":"保留人工描述"}],
                  ["period","kind","ref","cause"], data=data)
    facts = {"id":"facts", "module":"aggregate",
             "dimensions":[{"key":name,"field":name} for name in fields],
             "measures":[{"key":"n","op":"count","unit":"条"}]}
    review = {"id":"review","module":"auxiliary_evidence","evidence_mode":"review","evidence_source":source.source,
              "evidence_model": True,"inputs":{"facts":"facts"},"evidence_fact_rows":"items",
              **{f"evidence_fact_{k}":k for k in fields},"evidence_fact_value":"n"}
    cols = [{"key": k, "label": v} for k,v in [("ref","对象"),("fact_value","事实"),
            ("cause","人工"),("model_hypothesis","模型建议"),("model_verify","模型核实"),("model_state","模型状态")]]
    report = {"title":"模型可缺项", "outputs":{"docx":[{"key":"docx","filename":"evidence.docx"}]},
              "chapters":[{"id":"ch","title":"合成核对","sections":[{"id":"sec","title":"证据核对",
                           "renderer":"table_section","metrics":["review"]}]}]}
    render = {"ledger_filename":"evidence.xlsx","ledgers":{"v":{"metric":"review","sheets":[
              {"sheet_name":"证据表","rows":"rows","strict_row_source":True,"columns":cols}]}},
              "content_templates":{"sections":{"sec":{"blocks":[
              {"type":"table","title":"证据表","metric":"review","rows":"rows","columns":cols}]}}}}
    write_profile(profile, {"data":data, "metrics":{"metrics":[facts,review]},"report":report,"render":render})
    fixture=profile.parent.parent/"synthetic.csv"
    fixture.write_text("period,kind,ref\n2026-02,主题,合成事项\n",encoding="utf-8")
    dataset.import_local(profile,data,fixture,replace=False)
    output=TerminatorAgent().generate_report(profile.parent.parent/"actual",profile_path=str(profile))
    assert model.calls==1
    paths={p.suffix:p for p in output.values()}
    assert {".docx",".xlsx"} <= paths.keys()
    workbook=load_workbook(paths[".xlsx"],data_only=True)
    assert ("合成事项",1,"保留人工描述",None,None,"无可用建议") in list(workbook["证据表"].values)
    word=Document(paths[".docx"])
    assert ["合成事项","1","保留人工描述","—","—","无可用建议"] in [
        [cell.text for cell in row.cells] for table in word.tables for row in table.rows]


def test_existing_connected_profile_rechecks_current_grant_before_reading_a_saved_version(profile, monkeypatch):
    import json
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    from urllib.parse import urlsplit

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import terminator.api.profile_sources as source_api
    import terminator.config.settings as config
    from terminator.api.auxiliary_evidence_routes import router

    class AuthorizedIndex(BaseHTTPRequestHandler):
        granted = True
        requested = []

        def log_message(self, *_):
            pass

        def do_GET(self):
            self.requested.append(urlsplit(self.path).path)
            if self.granted:
                status, body = 200, {DATA["es_index"]: {"mappings": {}}}
            else:
                status, body = 403, {"error": {"type":"security_exception","reason":"synthetic read grant withdrawn"}}
            encoded = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Elastic-Product", "Elasticsearch")
            self.end_headers()
            self.wfile.write(encoded)

    service = HTTPServer(("127.0.0.1", 0), AuthorizedIndex)
    runner = Thread(target=service.serve_forever, daemon=True)
    runner.start()
    configured = config.Settings.model_construct(
        es_url=f"http://127.0.0.1:{service.server_port}", es_profile_bind_index=DATA["es_index"])
    monkeypatch.setattr(config, "get_settings", lambda: configured)
    monkeypatch.setattr(source_api, "get_settings", lambda: configured)
    try:
        connected = {**DATA, "engine":"elasticsearch","connected_read_only":True}
        (profile / "data.json").write_text(json.dumps(connected))
        (profile / "metrics.json").write_text('{"metrics":[]}')
        (profile / "report.json").write_text('{"id":"test","title":"Test","chapters":[]}')
        current = save(profile, "personnel", ROWS, FIELDS, data=connected)
        app = FastAPI()
        app.include_router(router(profile.parent, lambda _: None))
        with TestClient(app) as client:
            version = f"/api/profiles/case/auxiliary-evidence/version/{current.source}/1?mode=personnel"
            before = client.get(version)
            assert before.status_code == 200 and before.json()["rows"][0]["people"] == 0
            AuthorizedIndex.granted = False
            denied = client.get(version)
            assert denied.status_code == 403 and set(denied.json()) == {"detail"}, denied.text
        assert AuthorizedIndex.requested == [f"/{DATA['es_index']}/_mapping"] * 2
    finally:
        service.shutdown()
        service.server_close()
        runner.join(timeout=2)
