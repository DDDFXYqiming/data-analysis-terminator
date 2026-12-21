from __future__ import annotations

import logging
from threading import Event
from types import SimpleNamespace

import pytest
from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
from elasticsearch import NotFoundError

from terminator.analysis.metrics.execution import execute_metrics, inspect_metric_work
from terminator.data import es_snapshot
from terminator.data.es_client import IncompleteSearch
from terminator.progress import PreviewCancelled


def _missing():
    meta = ApiResponseMeta(404, "1.1", HttpHeaders(), 0, NodeConfig("http", "localhost", 9200))
    return NotFoundError("synthetic-private-id", meta, {"succeeded": False, "num_freed": 0})


class Client:
    def __init__(self, *, lose_on=None, close_error=None, incomplete_open=False):
        self.lose_on = lose_on
        self.close_error = close_error
        self.incomplete_open = incomplete_open
        self.opens = 0
        self.closes = []
        self.calls = []
        self.renewed = Event()
        self.lease = ""
        self.indices = SimpleNamespace(get_field_mapping=self.field_mapping)
        self.maps = []

    def options(self, **kwargs):
        assert kwargs == {"request_timeout": 5, "max_retries": 0}
        return self

    def open_point_in_time(self, *, index, keep_alive):
        assert index == "authorized" and keep_alive == es_snapshot.KEEP_ALIVE
        self.opens += 1
        self.lease = "synthetic-private-id"
        return {"id": self.lease, "_shards": {"failed": int(self.incomplete_open)}}

    def close_point_in_time(self, *, id):
        self.closes.append(id)
        assert id == self.lease
        if self.close_error:
            raise self.close_error
        return {"succeeded": True}

    def field_mapping(self, *, index, fields):
        self.maps.append((index, fields))
        return {"authorized": {"mappings": {}}}

    def search(self, *, body, allow_partial_search_results):
        assert body["pit"]["id"] == self.lease and allow_partial_search_results is False
        self.calls.append(body)
        heartbeat = body.get("query") == {"match_none": {}}
        if self.lose_on == ("heartbeat" if heartbeat else "read"):
            self.renewed.set()
            raise _missing()
        self.lease = f"synthetic-private-id-{len(self.calls)}"
        if heartbeat:
            self.renewed.set()
        start = 1 + body.get("search_after", [0])[-1]
        hits = [] if body.get("size") == 0 else [{"sort": [start], "_source": {"safe": start}}]
        return {"pit_id": self.lease, "hits": {"total": {"value": 2, "relation": "eq"}, "hits": hits}}


def test_renewal_and_pagination_share_the_latest_id_with_metadata_and_exact_count(monkeypatch):
    monkeypatch.setattr(es_snapshot, "HEARTBEAT_SECONDS", 0.005)
    client = Client()
    with es_snapshot.PointInTime(client, "authorized") as snapshot:
        assert client.renewed.wait(2)
        with pytest.raises(ValueError, match="未绑定"):
            snapshot.count(index="elsewhere", query={"match_all": {}})
        with pytest.raises(ValueError, match="未绑定"):
            snapshot.field_mapping(index="elsewhere", fields=["safe"])
        assert snapshot.field_mapping(index="authorized", fields=["safe"]) == {"authorized": {"mappings": {}}}
        assert snapshot.count(index="authorized", query={"match_all": {}})["count"] == 2
        pages = list(snapshot.pages({"size": 1, "_source": ["safe"]}))
        assert [page["hits"]["hits"][0]["_source"]["safe"] for page in pages] == [1, 2]
    assert client.maps == [("authorized", ["safe"])]
    assert client.opens == 1 and client.closes == [client.lease]
    assert all("index" not in call for call in client.calls)
    heartbeats = [c for c in client.calls if c.get("query") == {"match_none": {}}]
    assert heartbeats and all(c["size"] == 0 and c["track_total_hits"] is False for c in heartbeats)


def test_lost_snapshot_does_not_retry_or_expose_id_when_cleaning_an_expired_resource(caplog):
    client = Client(lose_on="read", close_error=_missing())
    with pytest.raises(es_snapshot.SnapshotLost, match="明细分页.*重新运行") as problem:
        with es_snapshot.PointInTime(client, "authorized") as snapshot:
            list(snapshot.pages({"size": 1}))
    assert not problem.value.__cause__ and problem.value.__suppress_context__
    assert "synthetic-private-id" not in str(problem.value) + caplog.text
    snapshot.__exit__()
    assert client.opens == len(client.calls) == len(client.closes) == 1


def test_failed_heartbeat_invalidates_view_even_if_later_searches_could_succeed(caplog, monkeypatch):
    monkeypatch.setattr(es_snapshot, "HEARTBEAT_SECONDS", 0.005)
    client = Client(lose_on="heartbeat")
    with pytest.raises(es_snapshot.SnapshotLost, match="快照续租"):
        with es_snapshot.PointInTime(client, "authorized") as snapshot:
            assert client.renewed.wait(2)
            # The signal is sent inside the serialized request; that request
            # must release the lock after setting the first failure.
            client.lose_on = None
            snapshot.read(index="authorized", body={"size": 0})
    assert client.opens == len(client.calls) == len(client.closes) == 1
    assert "synthetic-private-id" not in caplog.text


@pytest.mark.parametrize("primary", [PreviewCancelled(), ValueError("原始统计失败")])
def test_cleanup_error_never_masks_primary_or_cancel_and_is_bounded(primary, caplog):
    client = Client(close_error=RuntimeError("synthetic-private-id"))
    with caplog.at_level(logging.WARNING), pytest.raises(type(primary)) as failure:
        with es_snapshot.PointInTime(client, "authorized"):
            raise primary
    assert failure.value is primary
    assert client.closes == [client.lease] and "按原有效期回收" in caplog.text
    assert "synthetic-private-id" not in caplog.text


def test_legacy_strict_open_reply_can_contain_only_the_id():
    class LegacyClient(Client):
        def open_point_in_time(self, *, index, keep_alive):
            reply = super().open_point_in_time(index=index, keep_alive=keep_alive)
            return {"id": reply["id"]}

    client = LegacyClient()
    with es_snapshot.PointInTime(client, "authorized") as snapshot:
        assert snapshot.count(index="authorized", query={"match_all": {}})["count"] == 2
    assert client.opens == len(client.calls) == len(client.closes) == 1


def test_partial_open_fails_with_the_original_reason_even_when_it_is_already_gone():
    client = Client(incomplete_open=True, close_error=_missing())
    with pytest.raises(IncompleteSearch, match="未能建立完整"):
        with es_snapshot.PointInTime(client, "authorized"):
            pytest.fail("不完整的快照不能供查询使用")
    assert client.closes == [client.lease]


def test_unattested_mixed_cache_is_not_combined_with_fresh_results():
    metric = {"id": "facts", "module": "aggregate", "measures": [{"key": "n", "op": "count"}]}
    scan = {"id": "scan", "module": "duplicate_groups"}
    context = {"es_index": "authorized", "data_profile": {}, "query": {"match_all": {}},
               "_verified_preview": {"scan": {"all_theme_rows": []}, "facts": {"values": {"n": -99}}}}
    work = inspect_metric_work(None, ("scan", "facts"), [scan, metric], context)
    assert [(item["work"], item["reason"]) for item in work] == [
        ("scan", "snapshot_recompute"), ("query", "snapshot_recompute"),
    ]
    independent = inspect_metric_work(None, ("facts",), [metric], context)
    assert [(item["work"], item["reason"]) for item in independent] == [("reuse", "verified")]


@pytest.mark.parametrize("used", [False, True, None])
def test_formal_checkpoint_cannot_use_a_changed_source_with_reused_or_unproven_facts(monkeypatch, tmp_path, used):
    from terminator import agent_core
    from terminator.api.profiles_io import write_profile

    target = tmp_path / "profiles" / "snapshot-checkpoint"
    target.mkdir(parents=True)
    write_profile(target, {
        "data": {"es_index": "authorized"},
        "metrics": {"metrics": [{"id": "n", "module": "count_total"}]},
        "report": {"title": "测试", "chapters": [{"id": "a", "number": 1, "title": "甲", "sections": [
            {"id": "s", "title": "小节", "metrics": ["n"]},
        ]}]},
        "render": {"content_templates": {"sections": {"s": {"blocks": [{"type": "text", "text": "测试"}]}}}},
    })
    agent = agent_core.TerminatorAgent()
    agent.last_rule_scope = SimpleNamespace(profile=target, rules=(), month="")
    settings = agent.settings
    cached = {"n": {"total": -99}}
    store = SimpleNamespace(save_checkpoint=lambda *_: pytest.fail("数据换版后不得留缓存"))
    monkeypatch.setattr(agent, "_metric_reuse", lambda *_: (store, object(), cached))
    monkeypatch.setattr(agent, "_verified_metric_key", lambda *_: False)

    def inputs(profile, *_):
        return ({"es": None, "data_profile": profile["data"]}, profile["metrics"]["metrics"], {}, {})

    def execute(_, metric_ids, metrics, context, **kwargs):
        assert context["_verified_preview"] == cached
        if used is not None:
            context["_verified_preview_used"] = used
        return {"n": {"total": 3}}

    monkeypatch.setattr(agent, "_metric_inputs", inputs)
    monkeypatch.setattr(agent_core, "execute_metrics", execute)
    assert agent.settings is settings
    if used is not False:
        with pytest.raises(ValueError, match="生成期间数据或统计口径已变化"):
            agent.analyze(profile_path=str(target), checkpoint_for_render=True)
    else:
        report = agent.analyze(profile_path=str(target), checkpoint_for_render=True)
        assert report.metric_results["n"]["total"] == 3


def test_expired_cleanup_alone_does_not_fail_a_completed_read(caplog):
    client = Client(close_error=_missing())
    with es_snapshot.PointInTime(client, "authorized") as snapshot:
        assert snapshot.count(index="authorized", query={"match_all": {}})["count"] == 2
    assert client.opens == len(client.closes) == 1
    assert "synthetic-private-id" not in caplog.text


def test_cancelling_mixed_progress_unwinds_after_short_lease_renewal(monkeypatch):
    monkeypatch.setattr(es_snapshot, "KEEP_ALIVE", "20ms")
    monkeypatch.setattr(es_snapshot, "HEARTBEAT_SECONDS", .005)
    client = Client(close_error=_missing())
    client.indices.get_mapping = lambda *, index: {index: {"mappings": {"properties": {}}}}
    metrics = [{"id": "scan", "module": "duplicate_groups"},
               {"id": "n", "module": "aggregate", "measures": [{"key": "n", "op": "count"}]}]
    context = {"es_index": "authorized", "data_profile": {}, "query": {"match_all": {}}}

    def cancel(stage, *_):
        if stage == "plan":
            assert client.renewed.wait(2)
            raise PreviewCancelled("用户主动取消")

    with pytest.raises(PreviewCancelled, match="用户主动取消"):
        execute_metrics(client, ("scan", "n"), metrics, context, on_progress=cancel)
    assert client.opens == len(client.closes) == 1
    assert client.calls and all(call["query"] == {"match_none": {}} for call in client.calls)


def _profile_parts(index, *, interleaved=False):
    columns = [{"key": "region", "label": "地区"}, {"key": "total", "label": "总量"},
               {"key": "hits", "label": "命中"}, {"key": "rate", "label": "比率"}]
    fields = {"day": "date", "month": "keyword", "region": "keyword",
              "opened": "keyword", "closed": "keyword", "routed": "boolean"}
    scan = {"id": "duration", "module": "elapsed_duration_audit", "duration_start_field": "opened",
            "duration_end_field": "closed", "duration_month_field": "month", "duration_region_field": "region",
            "duration_quality_axes": ["@month", "region"]}
    facts = {
        "id": "facts", "module": "aggregate",
        "dimensions": [{"key": "month", "field": "month"}, {"key": "region", "field": "region"}],
        "measures": [{"key": "total", "op": "count", "unit": "条"},
                     {"key": "hits", "op": "count", "unit": "条",
                      "where": [{"field": "routed", "op": "eq", "value": True}]}],
    }
    ratio = {"id": "ratio", "module": "row_formula", "inputs": {"source": "facts"},
             "formula_result_rows": "items", "formula_result_grain": ["month", "region"],
             "formula_bindings": ["n=hits", "d=total"], "formula_expression": "n/d"}
    joined = {"id": "joined", "module": "result_key_join", "inputs": {"left": "facts", "right": "ratio"},
              "join_keys": ["month", "region"], "join_left_rows": "items", "join_left_keys": ["month", "region"],
              "join_left_columns": ["total=total", "hits=hits"], "join_right_rows": "rows",
              "join_right_keys": ["month", "region"], "join_right_columns": ["formula_value=rate"]}
    native_count = {"id": "legacy_total", "module": "count_total"}
    quality_columns = [{"key": "count", "label": "扫描量"}]
    data = {"adapter": "field_pool", "es_index": index, "date_field": "day", "month_field": "month",
            "required_fields": list(fields), "field_types": fields}
    order = [scan, facts, ratio, joined, native_count]
    prefix = []
    ledger_prefix = {}
    if interleaved:
        order.insert(0, {**facts, "id": "before"})
        prefix = [{"type": "table", "metric": "before", "rows": "items", "columns": columns[:2]}]
        ledger_prefix["before"] = {"metric": "before", "sheets": [
            {"sheet_name": "前置计数", "rows": "items", "columns": columns[:2]},
        ]}
    return {
        "data": data,
        "metrics": {"metrics": order},
        "report": {"title": "同一数据视图", "outputs": {"docx": [{"key": "same-view", "filename": "同一数据视图.docx"}]},
                   "chapters": [{"id": "ch", "number": 1, "title": "同一范围",
            "sections": [{"id": "s", "title": "逐表核对", "renderer": "table_section",
                          "metrics": [m["id"] for m in order]}]}]},
        "render": {"content_templates": {"sections": {"s": {"blocks": [
            *prefix, {"type": "table", "metric": "duration", "rows": "quality_summary_rows", "columns": quality_columns},
            {"type": "table", "metric": "joined", "rows": "rows", "columns": columns},
        ]}}}, "ledger_directory": True, "ledgers": {
            **ledger_prefix, "scan": {"metric": "duration", "sheets": [{"sheet_name": "扫描结果", "rows": "quality_summary_rows",
                                                       "columns": quality_columns}]},
            "join": {"metric": "joined", "sheets": [{"sheet_name": "汇总与比例", "rows": "rows", "columns": columns}]},
        }},
    }


def _verify_formal_tables(docx, xlsx, expected_total, expected_rows, *, interleaved=False):
    from docx import Document
    from openpyxl import load_workbook

    book = load_workbook(xlsx, data_only=True)
    try:
        assert list(book["扫描结果"].values)[-1] == (expected_total,)
        if interleaved:
            before = [row for row in book["前置计数"].values if row[0] in {"北", "南"}]
            assert sorted(before) == sorted(row[:2] for row in expected_rows)
        rows = [row[:4] for row in list(book["汇总与比例"].values) if row[0] in {"北", "南"}]
        assert sorted(row[:3] for row in rows) == sorted(row[:3] for row in expected_rows), rows
        assert {row[0]: row[-1] for row in rows} == pytest.approx({row[0]: row[-1] for row in expected_rows})
    finally:
        book.close()
    table = [[cell.text for cell in row.cells] for t in Document(docx).tables for row in t.rows]
    assert [str(expected_total)] in table
    for region, total, hits, rate in expected_rows:
        if interleaved:
            assert [region, str(total)] in table
        matches = [row for row in table if row[:3] == [region, str(total), str(hits)]]
        assert len(matches) == 1 and float(matches[0][3]) == pytest.approx(rate, abs=.005), table


def test_profile_requests_word_and_both_formats_read_ordinary_fixture(tmp_path):
    from terminator.analysis.metrics.result_contract import validate_links
    from terminator.api.profiles_io import write_profile
    from terminator.render.docx_report import render_all_docx
    from terminator.render.xlsx_ledger import render_ledger

    parts = _profile_parts("isolated-test-index", interleaved=True)
    order = parts["metrics"]["metrics"]
    validate_links(order, {metric["id"]: metric for metric in order})
    profile = tmp_path / "profile"
    profile.mkdir()
    write_profile(profile, parts)
    expected = [("北", 3, 2, 2/3), ("南", 1, 0, 0)]
    report = {"metric_results": {"duration": {"quality_summary_rows": [{"count": 4}]},
        "before": {"items": [{"region": item[0], "total": item[1]} for item in expected]},
        "joined": {"rows": [dict(zip(("region", "total", "hits", "rate"), item, strict=True)) for item in expected]}}}
    word = render_all_docx(report, {}, tmp_path, str(profile))["same-view"]
    sheet = render_ledger(report, parts["render"], tmp_path / "formal.xlsx")
    _verify_formal_tables(word, sheet, 4, expected, interleaved=True)


def test_real_single_portable_aggregate_opens_and_releases_a_complete_view():
    import os
    from urllib.parse import urlsplit
    from uuid import uuid4

    from elasticsearch import Elasticsearch, helpers

    url = os.environ.get("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for isolated live Elasticsearch")
    assert urlsplit(url).hostname == "127.0.0.1", "the snapshot proof only uses an isolated loopback cluster"
    index = f"dat-test-single-snapshot-{uuid4().hex}"
    fields = {"region": "keyword"}
    measure = {"id": "facts", "module": "aggregate",
               "dimensions": [{"key": "region", "field": "region"}],
               "measures": [{"key": "n", "op": "count", "unit": "条"}]}
    context = {"es_index": index, "data_profile": {"field_types": fields}, "query": {"match_all": {}}}
    with Elasticsearch(url) as es:
        es.indices.create(index=index, settings={"number_of_shards": 2, "number_of_replicas": 0},
                          mappings={"properties": {"region": {"type": "keyword"}}})
        try:
            helpers.bulk(es, ({"_index": index, "_source": {"region": region}} for region in ["北", "北", "南"]),
                         refresh=True)
            result = execute_metrics(es, ("facts",), [measure], context)["facts"]
            assert result["total"] == 3
            assert {row["region"]: row["n"] for row in result["items"]} == {"北": 2, "南": 1}
            stats = es.indices.stats(index=index, metric="search")["indices"][index]["total"]["search"]
            assert stats["open_contexts"] == 0
            print("single portable aggregate", es.info()["version"]["number"], "confirmed 2+1=3 and zero contexts")
        finally:
            es.indices.delete(index=index)


@pytest.mark.parametrize("interleaved", [False, True], ids=["scan-first", "aggregate-scan-aggregate"])
def test_real_formal_report_keeps_one_view_across_a_long_scan_and_retries(tmp_path, monkeypatch, interleaved):
    import importlib
    import io
    import os
    import time
    from pathlib import Path
    from urllib.parse import quote, urlsplit
    from uuid import uuid4

    from elasticsearch import Elasticsearch, helpers
    from fastapi.testclient import TestClient

    from terminator.analysis.metrics.standalone import _record_scan, elapsed_duration_audit
    from terminator.analysis.portable import runtime
    from terminator.api.profiles_io import write_profile
    from terminator.config.settings import get_settings

    url = os.environ.get("DAT_TEST_ES_URL")
    index = f"dat-test-mixed-snapshot-{uuid4().hex}"
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for isolated live Elasticsearch")
    assert urlsplit(url).hostname == "127.0.0.1", "the snapshot proof only uses an isolated loopback cluster"
    day = "2026-02-08"
    job_profile = tmp_path / "profiles" / "mixed"
    job_profile.mkdir(parents=True)
    parts = _profile_parts(index, interleaved=interleaved)
    fields = parts["data"]["field_types"]
    write_profile(job_profile, parts)
    app = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(app, "PROFILES_DIR", job_profile.parent)
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    monkeypatch.setenv("ES_URL", url)
    monkeypatch.setenv("ES_PROFILE_BIND_INDEX", index)
    monkeypatch.setenv("LLM_MODEL", "")
    monkeypatch.setenv("LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("ENABLE_SCHEDULE", "false")
    monkeypatch.setenv("UPLOAD_REPORT_ENABLED", "false")
    get_settings.cache_clear()

    def entry(region, routed):
        return {"day": day, "month": day[:7], "region": region, "opened": "20260208080000",
                "closed": "20260208100000", "routed": routed}

    normalize = elapsed_duration_audit.Module.normalize_pages
    live_search = es_snapshot.PointInTime.search
    probe = {"mode": "expire", "kept": 0, "opens": 0}
    order = []
    run_portable = runtime.run

    def trace_portable(query, metric, context):
        result = run_portable(query, metric, context)
        if probe["mode"] == "append":
            order.append((metric, result["total"]))
        return result

    monkeypatch.setattr(runtime, "run", trace_portable)
    original_open = es_snapshot.PointInTime.__enter__

    def capture_open(current):
        probe["opens"] += 1
        return original_open(current)

    def capture_renewal(current, body, **kwargs):
        reply = live_search(current, body, **kwargs)
        if body.get("query") == {"match_none": {}}:
            probe["kept"] += 1
        assert "pit_id" not in reply
        return reply

    monkeypatch.setattr(es_snapshot.PointInTime, "search", capture_renewal)
    monkeypatch.setattr(es_snapshot, "KEEP_ALIVE", "2s")
    monkeypatch.setattr(es_snapshot, "HEARTBEAT_SECONDS", .25)
    monkeypatch.setattr(_record_scan, "_PAGE_SIZE", 1)

    with Elasticsearch(url) as es:
        es.indices.create(index=index, settings={"number_of_replicas": 0},
                          mappings={"properties": {key: {"type": kind} for key, kind in fields.items()}})
        try:
            helpers.bulk(es, ({"_index": index, "_id": str(i), "_source": doc}
                              for i, doc in enumerate([entry("北", True), entry("北", False), entry("南", False)])),
                         refresh=True)
            ready = es.cluster.health(index=index, wait_for_status="green", timeout="5s")
            assert ready["status"] == "green" and ready["timed_out"] is False
            assert es.count(index=index)["count"] == 3

            def inject(module, definition, pages, context):
                def exercise():
                    yield next(pages)
                    if probe["mode"] == "expire":
                        # Test-only deterministic server-side removal, not a
                        # substitute reader. The next genuine page gets HTTP 404.
                        with active[0]._lock:
                            es.close_point_in_time(id=active[0]._id)
                    if probe["mode"] == "append":
                        started = time.monotonic()
                        es.index(index=index, id="appended", document=entry("北", True), refresh="wait_for")
                        assert es.count(index=index)["count"] == 4
                        time.sleep(3.1)
                        probe["waited"] = time.monotonic() - started
                    yield from pages
                result = normalize(module, definition, exercise(), context)
                if probe["mode"] == "append":
                    order.append(("duration", result["quality_summary_rows"][0]["count"]))
                return result

            active = []

            def capture_active(current):
                answer = capture_open(current)
                active[:] = [current]
                return answer

            monkeypatch.setattr(es_snapshot.PointInTime, "__enter__", capture_active)
            monkeypatch.setattr(elapsed_duration_audit.Module, "normalize_pages", inject)

            def run(client):
                start = client.post("/api/reports/run", json={"profile": job_profile.name})
                assert start.status_code == 200, start.text
                job = start.json()["jobId"]
                for _ in range(240):
                    reply = client.get(f"/api/reports/jobs/{job}")
                    assert reply.status_code == 200, reply.text
                    state = reply.json()
                    if state["status"] not in {"running", "queued"}:
                        print(job, state["status"], state.get("error", ""))
                        return job, state
                    time.sleep(.1)
                pytest.fail(f"official report job did not finish: {state['status']}")

            def open_contexts():
                return es.indices.stats(index=index, metric="search")["indices"][index]["total"]["search"]["open_contexts"]

            def downloads(client, job, state, expected_total, expected_rows):
                assert state["status"] == "done", state
                files = {}
                for output in state["outputs"]:
                    name = output["name"]
                    fmt = Path(name).suffix
                    if fmt in (".docx", ".xlsx"):
                        reply = client.get(f"/api/reports/jobs/{job}/files/{quote(name, safe='')}")
                        assert reply.status_code == 200, reply.text if reply.status_code != 200 else ""
                        files[fmt] = reply.content
                        dest = Path(os.environ.get("DAT_MIXED_SNAPSHOT_EVIDENCE", tmp_path)) / f"{job}{fmt}"
                        dest.write_bytes(reply.content)
                assert set(files) == {".docx", ".xlsx"}
                _verify_formal_tables(io.BytesIO(files[".docx"]), io.BytesIO(files[".xlsx"]),
                                      expected_total, expected_rows, interleaved=interleaved)
                print("actual Word and Excel", job, expected_total, expected_rows)

            with TestClient(app.create_app()) as client:
                if not interleaved:
                    _, failed = run(client)
                    assert failed["status"] == "error" and "请重新运行整个任务" in str(failed)
                    assert not failed.get("outputs") and open_contexts() == 0
                probe["mode"] = "append"
                old_job, old = run(client)
                assert probe["waited"] >= 3.1 and probe["kept"] >= 2
                expected_order = ([("before", 3)] if interleaved else []) + [("duration", 3), ("facts", 3)]
                assert order == expected_order, order
                print("snapshot metric order", order)
                downloads(client, old_job, old, 3, [("北", 2, 1, .5), ("南", 1, 0, 0)])
                assert open_contexts() == 0
                if not interleaved:
                    probe["mode"] = "normal"
                    new_job, new = run(client)
                    downloads(client, new_job, new, 4, [("北", 3, 2, 2/3), ("南", 1, 0, 0)])
                    assert open_contexts() == 0
                assert probe["opens"] == (1 if interleaved else 3)
        finally:
            es.indices.delete(index=index)
            get_settings.cache_clear()
