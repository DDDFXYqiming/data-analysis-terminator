from contextlib import ExitStack
from dataclasses import replace
import importlib
from io import BytesIO
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from scripts.benchmark_shared_scan import SCHEMA, exercise, rows, settings
from terminator.analysis.metrics import execution
from terminator.analysis.metrics.standalone._record_scan import RecordCollector, SharedPage
from terminator.config.schema import MetricDefinition
from terminator.data import dataset
from terminator.progress import PreviewCancelled


def request(name, context, fields, *, filters=None, module="elapsed_duration_audit", scope="default", inputs=None):
    definition = MetricDefinition(name, module, params={"scope": scope}, inputs=inputs or {})
    body = {"query": filters or {"match_all": {}}, "_source": fields}
    return execution._Request(definition, SimpleNamespace(record_collector=lambda *_: None), context, body, True, True)


def test_share_only_opted_in_explicit_fields_same_source_scope_and_authority():
    data = {"connected_read_only": True, "field_types": {"start": "keyword", "end": "keyword"}}
    context = {"data_profile": data, "snapshot": object(), "es": object()}
    lead = request("lead", context, ["start"])
    matching = [request(f"other{i}", context, ["end"], module="duplicate_groups") for i in range(4)]
    separate = [
        request("different_scope", context, ["start"], scope="all"),
        request("different_filter", context, ["start"], filters={"term": {"start": "other"}}),
        request("unapproved", context, ["start", "private"]),
        request("wildcard", context, ["*"]),
        request("nested", context, ["foo.bar"]),
        request("missing", context, []),
        request("sensitive", context, ["start"], module="source_detail"),
        request("old_unopted", context, ["start"], module="topic_facts"),
        request("dependent", context, ["start"], inputs={"source": "lead"}),
        request("different_grant", {**context, "data_profile": dict(data)}, ["end"]),
        request("different_snapshot", {**context, "snapshot": object()}, ["end"]),
        request("different_client", {**context, "es": object()}, ["end"]),
        replace(request("local_row_filter", context, ["end"]), record_scope=SimpleNamespace(
            where=("synthetic row predicate",), timezone="UTC")),
    ]
    groups = execution._scan_groups([lead, *matching, *separate])
    assert {k: tuple(req.definition.id for req in v) for k, v in groups.items()} == {
        "lead": ("lead", "other0", "other1", "other2"),
    }


def test_page_payload_only_has_original_fields_and_prepare_is_once(monkeypatch):
    calls, finishes, snapshots, closed, seen_progress = [], [], [], [], []
    fields = [
        ("start", "end", "local"),
        ("start", "end", "other"),
        ("region", "public_text"),
        ("region", "known_text"),
    ]

    def collector(mid, wanted):
        def prepare(page):
            calls.extend(("parsed", x["_source"]["start"], x["_source"]["end"]) for x in page)
            return [x["_source"]["start"] + x["_source"]["end"] for x in page]

        def consume(page, transformed=None):
            assert all(set(hit["_source"]) == set(wanted) for hit in page)
            assert all(hit["_source_row"] == 9 for hit in page)
            if mid in (0, 1):
                assert transformed == [7]
            calls.append(("consume", mid))

        def finish():
            finishes.append(mid)
            return {"mid": mid}

        hook = SharedPage(("timings", "start", "end"), prepare, consume) if mid in (0, 1) else None
        return RecordCollector(consume, finish, lambda: closed.append(mid), hook)

    def pages(body):
        snapshots.append(body)
        provided = dict(start=3, end=4, local="only0", other="only1", region="both",
                        public_text="only2", known_text="only3", not_in_request="never")
        yield {"hits": {"total": {"value": 1, "relation": "eq"}, "hits": [
            {"_source_row": 9, "_source": provided},
        ]}}

    def unrelated(*_):
        pytest.fail("shared mixed metrics must use the supplied snapshot, not legacy scrolling")

    monkeypatch.setattr(execution, "scroll_pages", unrelated)
    group = tuple(replace(request(f"m{i}", {}, list(column_names)),
                          module=SimpleNamespace(record_collector=lambda *_, n=i, fs=column_names: collector(n, fs)))
                  for i, column_names in enumerate(fields))
    with ExitStack() as resources:
        first, late = execution._normalize_scanned(None, "scope", group[0], {},
            lambda *event: seen_progress.append(event), 0, 4, partners=group[1:],
            collector_stack=resources, snapshot=SimpleNamespace(pages=pages))
        assert first == {"mid": 0} and finishes == [0] and not closed
        assert late["m2"]() == {"mid": 2} and finishes == [0, 2]
    assert closed == [3, 2, 1, 0]
    assert calls == [("parsed", 3, 4), ("consume", 0), ("consume", 1), ("consume", 2), ("consume", 3)]
    assert len(snapshots) == 1 and snapshots[0]["_source"] == [
        "start", "end", "local", "other", "region", "public_text", "known_text",
    ]
    assert all(event[1] == 0 and event[2] == 4 for event in seen_progress)
    assert any("已扫描 1/1 条明细" in event[-1] for event in seen_progress)


def test_four_consumers_all_close_on_shared_read_cancellation(monkeypatch):
    closed = []

    def build(mid):
        def consume(_):
            if mid == 2:
                raise PreviewCancelled("合成取消")
        return RecordCollector(consume, lambda: pytest.fail("cancelled results cannot finish"), lambda: closed.append(mid))

    def pages(*_):
        yield {"hits": {"total": {"value": 1, "relation": "eq"}, "hits": [{"_source": {"start": "same"}}]}}

    monkeypatch.setattr(execution, "scroll_pages", pages)
    group = tuple(replace(request(f"m{i}", {}, ["start"]),
                          module=SimpleNamespace(record_collector=lambda *_, n=i: build(n))) for i in range(4))
    with pytest.raises(PreviewCancelled, match="合成取消"), ExitStack() as resources:
        execution._normalize_scanned(None, "scope", group[0], {}, None, 0, 4,
                                     partners=group[1:], collector_stack=resources)
    assert closed == [3, 2, 1, 0]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="resource benchmark uses Linux descriptor counters")
def test_real_duckdb_shared_and_separate_keep_exact_totals_and_cache_rules(tmp_path):
    opts = dict(n=88, keys=29, width=40, skew=68)
    independent = exercise(tmp_path / "independent", share=False, **opts)
    shared = exercise(tmp_path / "shared", share=True, **opts)
    for stage in independent:
        assert independent[stage]["verified"] == shared[stage]["verified"]
    assert [v["scans"] for v in independent.values()] == [4, 0, 4, 4]
    assert [v["scans"] for v in shared.values()] == [1, 0, 1, 1]
    assert shared["cold"]["verified"]["duration_region"] == [88, 44]
    assert shared["changed_rule"]["verified"]["duration_region"] == [88, 88]
    assert shared["append"]["verified"]["duration_region"] == [99, 99]


def test_normal_formal_job_uses_shared_scan_and_downloads_both_files(tmp_path, caplog, monkeypatch):
    from docx import Document
    from fastapi.testclient import TestClient
    from openpyxl import load_workbook

    profile, data, *_ = settings(tmp_path)
    source = list(rows(32, 7, 40, 68))
    dataset.publish_rows(profile, data, SCHEMA, lambda: (len(source), iter(source)), replace=True)
    app = importlib.import_module("terminator.api.app")
    monkeypatch.setattr(app, "PROFILES_DIR", profile.parent)
    monkeypatch.setattr(app, "REPO_ROOT", tmp_path)
    with TestClient(app.create_app()) as client, caplog.at_level("INFO"):
        started = client.post("/api/reports/run", json={"profile": profile.name})
        assert started.status_code == 200, started.text
        job = started.json()["jobId"]
        for _ in range(200):
            state = client.get(f"/api/reports/jobs/{job}").json()
            if state["status"] not in ("queued", "running"):
                break
            time.sleep(.05)
        assert state["status"] == "done", state
        files = {}
        for entry in state["outputs"]:
            suffix = Path(entry["name"]).suffix
            if suffix in (".docx", ".xlsx"):
                r = client.get(f'/api/reports/jobs/{job}/files/{quote(entry["name"], safe="")}')
                assert r.status_code == 200
                files[suffix] = r.content
    book = load_workbook(BytesIO(files[".xlsx"]), data_only=True)
    try:
        assert tuple(book["扫描"].values)[-1] == (32,)
    finally:
        book.close()
    word = Document(BytesIO(files[".docx"]))
    assert any([c.text for c in row.cells] == ["32"] for table in word.tables for row in table.rows)
    logs = [r.message for r in caplog.records if r.message.startswith("Metric scan ")]
    assert logs and any("scanned=32" in msg and "consumers=4" in msg for msg in logs)
    print("formal shared-scan Word and XLSX", job, "32")


def test_deferred_finish_checkpoint_keeps_current_metric_and_can_cancel(monkeypatch):
    from itertools import count

    ticks = count(step=2)
    events, closed = [], []
    monkeypatch.setattr(execution, "monotonic", lambda: next(ticks))

    def collector(definition, context):
        def finish():
            if definition.id == "m2":
                context["_scan_checkpoint"]()
                pytest.fail("deferred cancellation must stop the reducer")
            return {"mid": definition.id}
        return RecordCollector(lambda page: None, finish, lambda: closed.append(definition.id))

    def pages(body):
        yield {"hits": {"total": {"value": 1, "relation": "eq"}, "hits": [{"_source": {"start": "same"}}]}}

    def progress(*event):
        events.append(event)
        if event[1] == 2 and "正在归并 m2" in event[-1]:
            raise PreviewCancelled("停止归并第 3 个指标")

    group = tuple(replace(request(f"m{i}", {}, ["start"]), module=SimpleNamespace(record_collector=collector))
                  for i in range(3))
    with pytest.raises(PreviewCancelled, match="停止归并第 3 个指标"), ExitStack() as resources:
        first, late = execution._normalize_scanned(None, "scope", group[0], {}, progress, 0, 4,
            snapshot=SimpleNamespace(pages=pages), partners=group[1:], collector_stack=resources)
        assert first == {"mid": "m0"}
        late["m2"](2)
    assert events[-1][1:3] == (2, 4)
    assert "m0 + m1 + m2" not in events[-1][-1]
    assert closed == ["m2", "m1", "m0"]
