from types import SimpleNamespace

import pytest

from terminator.analysis.metrics.execution import inspect_metric_work
from terminator.analysis.mixed_receipt import MixedReceipt
from terminator.analysis.result_store import ResultKey, ResultStore
from terminator.data.es_client import IncompleteSearch
from terminator.data.es_reuse import observable_revision
from terminator.data.es_snapshot import PageBudget, PointInTime
from terminator.progress import PreviewCancelled


def test_adaptive_pages_retry_same_cursor_never_repeat_coverage_and_cancel(monkeypatch):
    hits = [{"sort": [i], "_source": {"v": ("重" * 100 if 256 <= i < 450 else "短")}} for i in range(890)]
    requests = []
    snapshot = PointInTime(None, "synthetic")

    def search(body, **_):
        start = (body.get("search_after") or [-1])[0] + 1
        requests.append((start, body["size"]))
        return {"hits": {"total": {"value": len(hits), "relation": "eq"}, "hits": hits[start:start+body["size"]]}}

    monkeypatch.setattr(snapshot, "search", search)
    budget = PageBudget(600, 25_000, 1_000)
    rows = [h for page in snapshot.pages({}, budget=budget) for h in page["hits"]["hits"]]
    assert rows == hits and requests[0] == (0, 256)
    retry_sizes = [size for start, size in requests if start == 256]
    assert len(retry_sizes) > 1 and retry_sizes[0] > 256
    assert retry_sizes == sorted(set(retry_sizes), reverse=True)
    assert 0 < budget.retries <= 5 and budget.peak_bytes <= 25_000
    assert all(1 <= size <= 600 for _, size in requests)

    def cancel():
        raise PreviewCancelled("停止")

    with pytest.raises(PreviewCancelled, match="停止"):
        list(snapshot.pages({}, budget=PageBudget(600, 25_000, 1_000), checkpoint=cancel))
    with pytest.raises(IncompleteSearch, match="单条.*字节预算"):
        list(snapshot.pages({}, budget=PageBudget(600, 25_000, 200)))


class Authorized:
    def __init__(self):
        self.seq = 11
        self.refresh = 7
        self.grant = {"names": ["synthetic"], "privileges": ["read"]}
        self.shard = {"total": 1, "successful": 1, "failed": 0}
        self.replicated = False
        self.ephemeral = "node-process"
        self.mapping_version = 3
        self.actual_search_grant = True
        self.security = SimpleNamespace(authenticate=lambda: {"username": "tester"},
                                        get_user_privileges=lambda: {"indices": [self.grant]})
        self.cluster = SimpleNamespace(state=self.state)
        self.indices = SimpleNamespace(stats=self.stats)

    def options(self, **kwargs):
        return self

    def count(self, **kwargs):
        if not self.actual_search_grant:
            raise PermissionError("test revocation")
        return {"_shards": self.shard, "count": 8}

    def state(self, **kwargs):
        return {"cluster_uuid": "cluster", "state_uuid": "state", "nodes": {"n1": {"ephemeral_id": self.ephemeral}},
                "metadata": {"indices": {"synthetic": {"mapping_version": self.mapping_version, "settings_version": 1,
                                                       "primary_terms": {"0": 2}}}}}

    def stats(self, **kwargs):
        entry = {"routing": {"state": "STARTED", "primary": True, "node": "n1"},
                 "seq_no": {"max_seq_no": self.seq, "global_checkpoint": self.seq},
                 "refresh": {"total": self.refresh, "external_total": self.refresh},
                 "docs": {"count": 8, "deleted": 0}}
        return {"_shards": self.shard,
                "indices": {"synthetic": {"uuid": "same-index", "shards": {"0": [entry] * (1 + self.replicated)}}}}


def test_same_count_updates_refresh_restarts_and_scope_have_no_false_hit():
    es = Authorized()
    first = observable_revision(es, "synthetic")
    assert first and observable_revision(es, "synthetic") == first
    for item in ("seq", "refresh", "mapping_version"):
        es.__dict__[item] += 1
        assert observable_revision(es, "synthetic") != first
        es.__dict__[item] -= 1
    es.ephemeral = "restarted-process"
    assert observable_revision(es, "synthetic") != first
    es.grant["query"] = '{"match_none":{}}'
    assert observable_revision(es, "synthetic") is None
    del es.grant["query"]
    es.actual_search_grant = False
    assert observable_revision(es, "synthetic") is None
    es.actual_search_grant = True
    es.replicated = True
    assert observable_revision(es, "synthetic") is None


def test_index_local_paragraph_proof_ignores_only_unrelated_cluster_state():
    es = Authorized()
    defaults = es.cluster.state
    mutable = {"state_uuid": "before", "primary_term": 2}

    def state(**kwargs):
        facts = defaults(**kwargs)
        facts["state_uuid"] = mutable["state_uuid"]
        facts["metadata"]["indices"]["synthetic"]["primary_terms"]["0"] = mutable["primary_term"]
        return facts

    es.cluster.state = state
    strict = observable_revision(es, "synthetic")
    scoped = observable_revision(es, "synthetic", index_local=True)
    assert strict and scoped and strict != scoped
    mutable["state_uuid"] = "after-another-index-changed"
    assert observable_revision(es, "synthetic") != strict
    assert observable_revision(es, "synthetic", index_local=True) == scoped
    for setting in ("seq", "refresh", "mapping_version"):
        before = getattr(es, setting)
        setattr(es, setting, before + 1)
        assert observable_revision(es, "synthetic", index_local=True) != scoped
        setattr(es, setting, before)
    mutable["primary_term"] += 1
    assert observable_revision(es, "synthetic", index_local=True) != scoped
    mutable["primary_term"] -= 1
    es.grant["field_security"] = {"grant": ["some_field"]}
    assert observable_revision(es, "synthetic", index_local=True) is None
    del es.grant["field_security"]
    es.actual_search_grant = False
    assert observable_revision(es, "synthetic", index_local=True) is None


def test_complete_sealed_group_or_no_reuse_and_preflight_quotes_rows(tmp_path, monkeypatch):
    es = Authorized()
    source = lambda: observable_revision(es, "synthetic")
    root = tmp_path / "profiles" / "case"
    root.mkdir(parents=True)
    store = ResultStore(root, {"data": {}, "metrics": {}}, None, None)
    key = ResultKey("legacy", "complete-key")
    facts = {"id": "facts", "module": "aggregate", "dimensions": [{"key": "region", "field": "region"}],
             "measures": [{"key": "n", "op": "count", "unit": "条"}]}
    scan = {"id": "scan", "module": "elapsed_duration_audit",
            "duration_start_field": "opened", "duration_end_field": "closed"}
    derived = {"id": "formula", "module": "row_formula", "inputs": {"source": "facts"},
               "formula_result_rows": "items", "formula_result_grain": ["region"],
               "formula_bindings": ["n=n"], "formula_expression": "n"}
    metrics = [scan, facts, derived]
    values = {"scan": {"quality_summary_rows": [{"count": 8}]}, "facts": {"total": 8}, "formula": {"rows": []}}

    def inspect():
        state = MixedReceipt(store, key, observe=source, verify_key=lambda: True)
        ctx = {"es_index": "synthetic", "data_profile": {"field_types": {"region": "keyword", "opened": "keyword", "closed": "keyword"}},
               "query": {"match_all": {}},
               "_verified_preview": values, "_mixed_es_receipt": state}
        return state, inspect_metric_work(es, ("scan", "facts", "formula"), metrics, ctx)

    state, work = inspect()
    assert [i["work"] for i in work] == ["scan", "query", "derive"]
    assert work[0]["reason"] == "snapshot_recompute" and work[0]["estimatedRows"] == 8
    store.save_mixed(key, state.plan, source(), {"scan": values["scan"]}, lambda: True)
    assert all(i["work"] != "reuse" for i in inspect()[1])
    store.save_mixed(key, state.plan, source(), {**values, "facts": {"complete": False}}, lambda: True)
    assert all(i["work"] != "reuse" for i in inspect()[1])

    state.capture(values)
    state.publish()
    reused, work = inspect()
    assert all((i["work"], i["reason"]) == ("reuse", "snapshot_verified") and "scanRound" not in i for i in work)
    reused.check_reuse()
    es.seq += 1
    with pytest.raises(ValueError, match="未发布"):
        reused.check_reuse()
    assert all(i["work"] != "reuse" for i in inspect()[1])
    es.seq -= 1

    # One upstream plan changed; never mix its newly calculated result with a cached scan.
    facts["measures"] = [{"key": "n", "op": "count", "unit": "条",
                          "where": [{"field": "region", "op": "eq", "value": "北"}]}]
    assert all(i["work"] != "reuse" for i in inspect()[1])
    es.actual_search_grant = False
    with pytest.raises(ValueError, match="未发布"):
        reused.check_reuse()
    assert store.load_mixed(key, state.plan, source()) is None
    es.actual_search_grant = True
    key = ResultKey("changed", "changed-rule-key")
    assert store.load_mixed(key, state.plan, source()) is None

    before = store.mixed_report.read_bytes()
    def fail(*_):
        raise OSError("interrupted")
    monkeypatch.setattr("terminator.analysis.result_store.atomic_write", fail)
    store.save_mixed(key, state.plan, source(), values, lambda: True)
    assert store.mixed_report.read_bytes() == before


def test_http_budget_applies_before_body_decode_and_does_not_change_other_reads():
    from terminator.data.es_response_limit import ResponseLimitExceeded, _BoundedPool, limit_response

    class Body:
        status = 200

        def __init__(self):
            self.headers = {}
            self.reads = []
            self.closed = self.released = False

        def read(self, limit, *, decode_content):
            assert not decode_content
            self.reads.append(limit)
            return b"x" * limit

        def close(self):
            self.closed = True

        def release_conn(self):
            self.released = True

    response = Body()
    calls = []
    pool = _BoundedPool(SimpleNamespace(urlopen=lambda *_, **kw: calls.append(kw) or response))
    assert pool.urlopen("GET", "/", headers={}) is response
    assert "preload_content" not in calls[-1]
    with limit_response(12), pytest.raises(ResponseLimitExceeded, match="未返回部分结果"):
        pool.urlopen("GET", "/", headers={})
    assert calls[-1]["preload_content"] is False and calls[-1]["headers"]["accept-encoding"] == "identity"
    assert response.reads == [13] and response.closed and response.released
    response.headers["content-length"] = "100"
    with limit_response(12), pytest.raises(ResponseLimitExceeded):
        pool.urlopen("GET", "/", headers={})
    assert response.reads == [13]


@pytest.mark.parametrize("interrupt", ["cancel", "manifest"])
def test_interrupted_report_never_reaches_history_or_job_download(tmp_path, monkeypatch, interrupt):
    import importlib
    import time

    from fastapi.testclient import TestClient
    from terminator import agent_core, report_history

    api = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(api, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(api, "PROFILES_DIR", tmp_path / "profiles")
    monkeypatch.setattr(api, "_jobs", {})
    original = agent_core.TerminatorAgent.generate_report
    partial = []

    def writer(agent, out, *args, **kwargs):
        path = out / "markdown" / "partial.md"
        path.parent.mkdir(parents=True)
        path.write_text("temporary")
        partial.append(path)
        if interrupt == "cancel":
            raise PreviewCancelled("synthetic cancellation")
        return original(agent, out, *args, **kwargs)

    monkeypatch.setattr(agent_core.TerminatorAgent, "generate_report", writer)
    if interrupt == "manifest":
        def fail(directory, **_):
            (directory / "manifest.json").write_text("{")
            raise OSError("synthetic interrupted write")
        monkeypatch.setattr(report_history, "write_manifest", fail)

    with TestClient(api.create_app()) as client:
        assert client.post("/api/profiles", json={"name": "synthetic", "engine": "duckdb",
                           "fields": [{"name": "amount", "type": "number"}]}).is_success
        assert client.post("/api/profiles/synthetic/import",
                           files={"file": ("data.csv", b"amount\n1\n")}).is_success
        reply = client.post("/api/reports/run", json={"profile": "synthetic"})
        assert reply.is_success, reply.text
        token = reply.json()["jobId"]
        for _ in range(100):
            result = client.get(f"/api/reports/jobs/{token}").json()
            if result["status"] not in ("running", "queued"):
                break
            time.sleep(.05)
        assert result["status"] == "error" and not result.get("outputs")
        assert partial and not partial[0].exists()
        history = client.get("/api/reports/history", params={"profile": "synthetic"})
        assert not history.json()["entries"]
        assert client.get(f"/api/reports/jobs/{token}/files/partial.md").status_code == 404
        assert client.get("/api/reports/history/.report-writing/files",
                          params={"path": partial[0].relative_to(tmp_path / "outputs" / ".report-writing").as_posix()}
                          ).status_code == 404


def test_executed_mixed_group_is_sealed_across_individual_metric_contexts(tmp_path, monkeypatch):
    from terminator.analysis.metrics import execution
    from terminator.analysis.portable import runtime

    class SharedView:
        def __init__(self, *_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def check(self, *_):
            pass

        read = count = field_mapping = check

    root = tmp_path / "profiles" / "sample"
    root.mkdir(parents=True)
    store = ResultStore(root, {"data": {}, "metrics": {}}, None, None)
    key = ResultKey("legacy", "sealed-key")
    reader = Authorized()
    receipt = MixedReceipt(store, key, observe=lambda: observable_revision(reader, "synthetic"),
                           verify_key=lambda: True)
    monkeypatch.setattr(execution, "PointInTime", SharedView)
    monkeypatch.setattr(execution, "_normalize_scanned", lambda *_a, **_kw: {"total": 8})
    monkeypatch.setattr(runtime, "open_executor", lambda *_a, **_kw: object())
    monkeypatch.setattr(runtime, "run", lambda *_: {"total": 8, "items": [], "complete": True})
    items = [{"id": "a", "module": "elapsed_duration_audit", "duration_start_field": "opened",
              "duration_end_field": "closed"},
             {"id": "b", "module": "aggregate", "measures": [{"key": "n", "op": "count"}]}]
    context = {"es_index": "synthetic", "data_profile": {"field_types": {"opened": "keyword", "closed": "keyword"}},
               "_mixed_es_receipt": receipt}
    result = execution.execute_metrics(reader, ("a", "b"), items, context)
    assert receipt.statistics == result and not store.mixed_report.exists()
    receipt.publish()
    assert store.load_mixed(key, receipt.plan, receipt.source) == result


def test_intake_deployment_can_choose_a_lower_than_calibration_ceiling():
    from terminator.config.settings import Settings

    assert Settings(ES_INTAKE_PAGE_ROWS=1).es_intake_page_rows == 1
    with pytest.raises(ValueError):
        Settings(ES_INTAKE_PAGE_ROWS=0)


def test_rules_with_additional_report_steps_are_not_in_the_sealed_group(tmp_path):
    from terminator.agent_core import TerminatorAgent

    agent = TerminatorAgent()
    agent.last_rule_scope = SimpleNamespace(rules=(object(),))
    context = {}
    assert agent._configure_mixed_receipt({"_dir": tmp_path, "data": {}}, context, {}, None,
                                          ResultKey("old", "whole")) is None
    assert "_mixed_es_receipt" not in context


def test_fifth_distinct_authorized_scan_keeps_preflight_and_has_no_estimate(tmp_path):
    import json

    from terminator.analysis.metrics.standalone import source_detail

    profile = tmp_path / "profiles" / "inspection"
    profile.mkdir(parents=True)
    directory = tmp_path / "data"
    directory.mkdir()
    index = "synthetic"
    uuid = "I" * 22
    scans = [{"id": f"detail_{i}", "module": "source_detail", "detail_fields": ["reading"],
              "detail_range_field": "reading", "detail_min": lower}
             for i, lower in enumerate([10, 20, 30, 40, 50, 10])]
    (directory / "table_access.json").write_text(json.dumps({
        profile.name: {item["id"]: {"index": index, "index_uuid": uuid, "fields": {"reading": "读数"}}
                       for item in scans},
    }), encoding="utf-8")

    class Reader:
        def __init__(self):
            self.queries = []
            self.indices = SimpleNamespace(get_settings=self.index_settings, get_mapping=self.mapping)

        def options(self, **_):
            return self

        def index_settings(self, **_):
            return {index: {"settings": {"index": {"uuid": uuid}}}}

        def mapping(self, **_):
            return {index: {"mappings": {"properties": {"reading": {"type": "long"}}}}}

        def count(self, *, index, query):
            self.queries.append(query)
            return {"count": 100 - len(self.queries), "_shards": {"total": 1, "successful": 1, "failed": 0}}

    reader = Reader()
    metrics = [{"id": "total", "module": "aggregate", "measures": [{"key": "n", "op": "count"}]}, *scans]
    context = {"es_index": index, "data_profile": {"es_index": index, "field_types": {"reading": "integer"}},
               "query": {"match_all": {}}, "profile_path": str(profile),
               source_detail.WORKBOOK: tuple(item["id"] for item in scans)}
    work = inspect_metric_work(reader, tuple(item["id"] for item in metrics), metrics, context)
    planned = work[1:]
    assert all(item["work"] == "scan" and item["reason"] == "snapshot_recompute" for item in planned)
    assert len({json.dumps(query, sort_keys=True) for query in reader.queries}) == len(reader.queries) == 4
    assert [item.get("estimatedRows") for item in planned] == [99, 98, 97, 96, None, 99]


def _intake_metric():
    return {"id": "intake", "module": "duplicate_groups", "duplicate_intake_audit": True,
            "duplicate_intake_month_field": "period", "province_field": "branch",
            "record_field": "loan", "content_field": "note"}


_INTAKE_FIELDS = {"period": "keyword", "branch": "keyword", "loan": "keyword", "note": "text"}


class IntakeReaderProbe:
    def __init__(self):
        self.calls = []
        self.rows = [{"sort": [i], "_source": {"period": "2026-01", "branch": "东",
                                               "loan": f"{i % 5:03d}", "note": "短备注"}} for i in range(301)]
        self.offset = 0

    def options(self, **_):
        return self

    def _result(self, offset, size):
        return {"hits": {"total": {"value": len(self.rows), "relation": "eq"}, "hits": self.rows[offset:offset+size]}}

    def open_point_in_time(self, *, index, **_):
        self.calls.append(("open_pit", index))
        return {"id": "synthetic-pit"}

    def close_point_in_time(self, *, id):
        assert id == "synthetic-pit"
        self.calls.append(("close_pit", id))

    def search(self, *, body, index=None, scroll=None, **_):
        size = body["size"]
        if scroll:
            self.calls.append(("scroll_search", index, size))
            self.offset = size
            return {**self._result(0, size), "_scroll_id": "synthetic-scroll"}
        assert index is None and body["pit"]["id"] == "synthetic-pit"
        offset = body.get("search_after", [-1])[0] + 1
        self.calls.append(("pit_search", size, offset))
        return self._result(offset, size)

    def scroll(self, *, scroll_id, **_):
        assert scroll_id == "synthetic-scroll"
        result = self._result(self.offset, 256)
        self.offset += 256
        return {**result, "_scroll_id": scroll_id}

    def clear_scroll(self, *, scroll_id):
        self.calls.append(("close_scroll", scroll_id))


@pytest.mark.parametrize("deployment,configured,wanted", [
    ("logs-*", None, "logs-*"),
    ("base", "logs-a,logs-b", "logs-a,logs-b"),
    ("base", "logs-a", "logs-a"),
])
def test_plain_intake_keeps_native_selectors_but_pit_for_one_index(tmp_path, deployment, configured, wanted):
    from terminator.agent_core import TerminatorAgent
    from terminator.analysis.metrics.execution import execute_metrics
    from terminator.config.settings import Settings

    reader = IntakeReaderProbe()
    profile = tmp_path / "profiles" / "ordinary"
    profile.mkdir(parents=True)
    data = {"field_types": _INTAKE_FIELDS, **({"es_index": configured} if configured else {})}
    agent = TerminatorAgent(Settings(ES_INDEX=deployment))
    agent.es = reader
    context, metrics, _, _ = agent._metric_inputs({"_dir": profile, "data": data,
                                                   "metrics": {"metrics": [_intake_metric()]}})
    result = execute_metrics(reader, ("intake",), metrics, context)["intake"]["intake_summary_rows"][0]
    assert (result["observed_rows"], result["global_distinct_ids"], result["global_id_excess"]) == (301, 5, 296)
    if configured == "logs-a":
        assert reader.calls == [("open_pit", wanted), ("pit_search", 256, 0),
                                ("pit_search", 4096, 256), ("close_pit", "synthetic-pit")]
    else:
        assert reader.calls == [("scroll_search", wanted, 256), ("close_scroll", "synthetic-scroll")]
    assert not list(tmp_path.rglob("keys.sqlite3"))


@pytest.mark.parametrize("mixed,connected", [(True, False), (False, True)])
def test_legacy_selector_never_replaces_mixed_or_connected_pit(mixed, connected):
    from terminator.analysis.metrics.execution import execute_metrics

    reader = IntakeReaderProbe()
    metrics = [_intake_metric()]
    if mixed:
        metrics.append({"id": "total", "module": "aggregate", "measures": [{"key": "n", "op": "count"}]})
    context = {"es_index": "logs-*",
               "data_profile": {"field_types": _INTAKE_FIELDS, "connected_read_only": connected}}
    with pytest.raises(ValueError, match="未授权读取" if connected else "单个索引"):
        execute_metrics(reader, tuple(m["id"] for m in metrics), metrics, context)
    assert not reader.calls


def test_only_complete_audited_public_text_statistics_can_join_mixed_receipt():
    from types import SimpleNamespace
    from terminator.analysis.metrics.execution import _audited_text_reader, _reuse_blocker
    from terminator.analysis.metrics.standalone import duplicate_exact, same_record_signals, similar_review as sim

    def allow(params):
        return _audited_text_reader(SimpleNamespace(
            scroll=True, definition=SimpleNamespace(module="duplicate_groups", params=params)))

    assert allow({duplicate_exact.DIAGNOSTICS: True})
    assert allow({same_record_signals.DUPLICATE_MODE: True})
    public = {sim.ONLY: True, sim.SPILL: True, sim.SUMMARY: True, sim.METHOD: sim.ADJACENT}
    assert allow(public)
    assert not allow({**public, sim.MODE: True})
    assert not allow({**public, sim.SPILL: False})
    assert not allow({**public, sim.METHOD: "representative"})
    assert not allow({})
    assert _reuse_blocker({"similar_review": {"status": "ok"},
                           "rowset_coverage": {"rows": "limited"}}) == "incomplete"
    assert _reuse_blocker({"similar_review": {"status": "partial"}}) == "incomplete"
    assert _reuse_blocker({"similar_review": {"status": "empty"}}) is None


def test_exact_intake_runtime_capacity_rejects_before_consuming_and_changes_receipt(monkeypatch, tmp_path):
    from terminator.analysis.metrics import execution
    from terminator.analysis.metrics.standalone import duplicate_intake as intake
    from terminator.config.schema import MetricDefinition
    from terminator.config.settings import Settings

    monkeypatch.delenv("ES_INTAKE_SCAN_ROWS", raising=False)
    assert Settings(_env_file=None).es_intake_scan_rows == 4_000_000
    assert Settings(ES_INTAKE_SCAN_ROWS=2**22).es_intake_scan_rows == 2**22
    with pytest.raises(ValueError):
        Settings(ES_INTAKE_SCAN_ROWS=5_000_001)
    fields = {"month": "keyword", "branch": "keyword", "loan": "keyword", "text": "text"}
    params = {intake.MODE: True, intake.MONTH: "month", "province_field": "branch",
              "record_field": "loan", "content_field": "text"}
    ctx = {"profile_path": str(tmp_path), "es_index": "synthetic", "data_profile": {"field_types": fields},
           "_metric_settings": Settings(ES_INTAKE_SCAN_ROWS=2)}
    definition = MetricDefinition("intake", "duplicate_groups", params=params)
    exhausted = []

    def pages(body, **kwargs):
        try:
            yield {"hits": {"total": {"value": 3, "relation": "eq"}, "hits": [
                {"_source": {"month": "2024-01", "branch": "A", "loan": str(i), "text": "example"}}
                for i in range(3)
            ]}}
        finally:
            exhausted.append("closed")

    view = SimpleNamespace(pages=pages)
    req = execution._request(definition, ctx)
    plan = execution._mixed_receipt_plan([req], ctx)
    with monkeypatch.context() as private:
        private.setattr(intake.Audit, "consume", lambda *_: pytest.fail("over capacity must never consume the page"))
        with pytest.raises(ValueError, match="完整读取 3 行，超过本部署扫描预算 2 行"):
            execution._normalize_scanned(None, "synthetic", req, {}, None, 0, 1, snapshot=view)
    allowed = {**ctx, "_metric_settings": Settings(ES_INTAKE_SCAN_ROWS=3)}
    ready = execution._request(definition, allowed)
    assert execution._mixed_receipt_plan([ready], allowed) != plan
    value = execution._normalize_scanned(None, "synthetic", ready, {}, None, 0, 1, snapshot=view)
    assert value["intake_summary_rows"][0]["global_distinct_ids"] == 3
    assert exhausted == ["closed", "closed"] and not list(tmp_path.rglob("keys.sqlite3"))


def test_mixed_similarity_receipt_rechecks_effective_deployment_capacity(monkeypatch, tmp_path):
    from terminator.analysis.metrics.standalone import similar_review as sim

    reader = Authorized()
    profile = tmp_path / "profiles" / "case"
    profile.mkdir(parents=True)
    store = ResultStore(profile, {"data": {}, "metrics": {}}, None, None)
    key = ResultKey("legacy", "similarity-deployment")
    metrics = [
        {"id": "similar", "module": "duplicate_groups", sim.ONLY: True, sim.SPILL: True,
         sim.SUMMARY: True, sim.BUDGETED: True, sim.METHOD: sim.ADJACENT},
        {"id": "facts", "module": "aggregate", "measures": [{"key": "n", "op": "count"}]},
    ]
    data = {"field_types": {"region": "keyword", "entity_id": "keyword", "topic": "keyword", "content": "text"}}
    budget = {"DAT_SIMILAR_MAX_SCAN_ROWS": "8", "DAT_SIMILAR_MAX_DISTINCT_TEXTS": "8",
              "DAT_SIMILAR_MAX_SPOOL_MIB": "4"}
    for name, value in budget.items():
        monkeypatch.setenv(name, value)

    def inspect():
        receipt = MixedReceipt(store, key, observe=lambda: observable_revision(reader, "synthetic"),
                               verify_key=lambda: True)
        work = inspect_metric_work(reader, ("similar", "facts"), metrics, {
            "es_index": "synthetic", "data_profile": data, "_mixed_es_receipt": receipt,
        })
        return receipt, work

    old, work = inspect()
    assert [x["work"] for x in work] == ["scan", "query"]
    old.capture({"similar": {"similar_review": {"status": "ok", "observed": 8},
                             "rowset_coverage": {"similar_dimension_rows": "complete"}},
                 "facts": {"total": 8}})
    old.publish()
    for name, value in budget.items():
        reused, work = inspect()
        assert [x["work"] for x in work] == ["reuse", "reuse"]
        # Formatting variations represent the same *effective* numeric capacity.
        monkeypatch.setenv(name, "0" + value)
        reused.check_reuse()
        monkeypatch.setenv(name, str(int(value) - 1))
        with pytest.raises(ValueError, match="未发布"):
            reused.check_reuse()
        assert [x["work"] for x in inspect()[1]] == ["scan", "query"]
        monkeypatch.setenv(name, value)


def test_prepared_similarity_uses_same_budget_for_reader_reducer_and_receipt(monkeypatch, tmp_path):
    from terminator.analysis.metrics import execution
    from terminator.analysis.metrics.standalone import similar_review as sim

    reader = Authorized()
    profile = tmp_path / "profiles" / "tiny"
    profile.mkdir(parents=True)
    store = ResultStore(profile, {"data": {}, "metrics": {}}, None, None)
    key = ResultKey("legacy", "frozen-similarity-budget")
    data = {"field_types": {"region": "keyword", "entity_id": "keyword", "topic": "keyword", "content": "text"}}
    metrics = [
        {"id": "similar", "module": "duplicate_groups", sim.ONLY: True, sim.SPILL: True,
         sim.SUMMARY: True, sim.BUDGETED: True, sim.METHOD: sim.ADJACENT},
        {"id": "facts", "module": "aggregate", "measures": [{"key": "n", "op": "count"}]},
    ]

    def prepare():
        receipt = MixedReceipt(store, key, observe=lambda: observable_revision(reader, "synthetic"),
                               verify_key=lambda: True)
        requests, *_ = execution._prepared_requests(reader, ("similar", "facts"), metrics, {
            "profile_path": str(profile), "es_index": "synthetic", "data_profile": data,
            "_mixed_es_receipt": receipt,
        }, False)
        return requests[0], receipt

    def pages(*args):
        yield {"hits": {"total": {"value": 4, "relation": "eq"}, "hits": [
            {"_source": {"region": "A", "entity_id": "B", "topic": "C", "content": "synthetic device note " + x}}
            for x in "abcd"
        ]}}

    monkeypatch.setenv("DAT_SIMILAR_MAX_SCAN_ROWS", "4")
    monkeypatch.setenv("DAT_SIMILAR_MAX_DISTINCT_TEXTS", "4")
    monkeypatch.setenv("DAT_SIMILAR_MAX_SPOOL_MIB", "1")
    first, old = prepare()
    monkeypatch.setenv("DAT_SIMILAR_MAX_SCAN_ROWS", "3")
    monkeypatch.setenv("DAT_SIMILAR_MAX_DISTINCT_TEXTS", "3")
    snapshot = SimpleNamespace(pages=pages)
    result = execution._normalize_scanned(reader, "synthetic", first, {}, None, 0, 1, snapshot=snapshot)
    assert result["similar_review"]["status"] == "ok" and result["similar_review"]["completed_texts"] == 4
    old.capture({"similar": result, "facts": {"total": 4}})
    old.publish()
    assert not store.mixed_report.exists()
    second, _ = prepare()
    with pytest.raises(ValueError, match="相似落盘扫描上限 3 行"):
        execution._normalize_scanned(reader, "synthetic", second, {}, None, 0, 1, snapshot=snapshot)
    assert not list(profile.rglob("ordered.sqlite"))
