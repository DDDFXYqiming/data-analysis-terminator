from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from terminator.analysis import terminology_scope as sc
from terminator.analysis.metrics.standalone import terminology_check as tc
from terminator.config.schema import MetricDefinition
from terminator.data.revisions import digest
from terminator.report_terminology import capture, read, record, save


def test_named_policy_and_explicit_override_preserve_legacy_defaults():
    data = {"terminology_policies": {"shared": {"max_terms": 2, "max_raw": 3}}}
    assert tc.policy({}, data) == (8, 2)
    assert tc.policy({"terminology_policy": "shared"}, data) == (2, 3)
    assert tc.policy({"terminology_policy": "shared", "terminology_max_raw": 0}, data) == (2, 0)
    for options in (
        {"terminology_policy": "absent"},
        {"terminology_max_terms": True},
        {"terminology_max_raw": 21},
        {"terminology_max_terms": 0},
    ):
        with pytest.raises(ValueError):
            tc.policy(options, data)


def test_budget_cap_error_and_true_absence_are_disjoint():
    terms = ("风阀", "冷机", "塔扇", "铁盒", "铜芯")
    es = Mock()
    # positive tag, failed tag/raw, proper tag/raw zero, raw-budget skip, candidate cap.
    es.count.side_effect = [
        {"count": 1},
        TimeoutError(),
        TimeoutError(),
        {"count": 0},
        {"count": 0},
        {"count": 0},
    ]
    states = tc.audit_candidates(terms, es, "synthetic", tag_fields=["tag"], max_terms=4, max_raw=2)
    assert list(states.values()) == ["tag_hit", "error", "no_match", "budget", "truncated"]
    counts = tc.counts(states)
    assert counts["candidate_total"] == 5 and counts["tag_checked"] == 1 and counts["raw_checked"] == 1
    assert (
        counts["query_errors"]
        == counts["no_match_terms"]
        == counts["skipped_terms"]
        == counts["truncated_terms"]
        == 1
    )
    assert counts["manual_review"] is True
    es.count.reset_mock()
    es.count.side_effect = [{"count": 1}] * 3
    checked = tc.audit_candidates(terms, es, "synthetic", tag_fields=["tag"], previous=states)
    assert checked == {
        "风阀": "tag_hit",
        "冷机": "tag_hit",
        "塔扇": "no_match",
        "铁盒": "tag_hit",
        "铜芯": "tag_hit",
    }
    assert es.count.call_count == 3  # Completed evidence is not read again.


def test_scope_uses_typed_saved_filter_and_actual_run_period():
    data = {
        "date_field": "day",
        "month_field": "month",
        "target_month": "2026-12",
        "field_types": {"team": "keyword", "day": "date", "month": "keyword"},
        "row_filters": [{"op": "eq", "field": "team", "value": "red"}],
    }
    context = {
        "data_profile": data,
        "es_index": "synthetic",
        "start_date": "2026-12-10",
        "end_date": "2026-12-12",
        "query": {"match_all": {}},
    }
    metric = MetricDefinition("chapter", "chapter_summary")
    scope = sc.bind_scope(context, metric)
    assert scope.query == {
        "bool": {
            "filter": [
                {"term": {"team": "red"}},
                {"range": {"day": {"gte": "2026-12-10"}}},
                {"range": {"day": {"lt": "2026-12-13"}}},
                {"term": {"month": "2026-12"}},
            ]
        }
    }
    count = {"count": 0}
    snapshot = SimpleNamespace(count=Mock(return_value=count))
    counter = sc.ScopedCounter(snapshot, scope)
    token = {"term": {"tag": "温度"}}
    assert counter.count(index="synthetic", query=token) == count
    snapshot.count.assert_called_once_with(
        index="synthetic", query={"bool": {"filter": [scope.query, token]}}
    )
    with pytest.raises(ValueError):
        sc.bind_scope({**context, "es_index": "synthetic-*"}, metric)


def test_current_scope_proves_before_and_after_and_never_reopens(monkeypatch):
    client = Mock()
    scope = sc.Scope("synthetic", {"match_all": {}}, "", {})
    events = []

    @contextmanager
    def pit(_es, index):
        events.append(("open", index))
        try:
            yield Mock()
        finally:
            events.append(("close", index))

    limits = iter(("same", "other"))
    monkeypatch.setattr(sc, "PointInTime", pit)
    monkeypatch.setattr(sc, "assert_access", lambda *_: events.append("access"))
    monkeypatch.setattr(sc, "observable_revision", lambda *_, **__: next(limits))
    with pytest.raises(ValueError, match="授权变化"):
        with sc.current_counter(client, scope, expected="same") as (_, version):
            assert version == "same"
    assert events == ["access", ("open", "synthetic"), "access", ("close", "synthetic")]
    limits = iter(("new",))
    events.clear()
    with pytest.raises(ValueError, match="版本或授权"):
        with sc.current_counter(client, scope, expected="old"):
            pytest.fail("version mismatch must not open a PIT")
    assert events == ["access"]


def test_receipt_is_private_source_and_artifact_bound(tmp_path: Path):
    target = tmp_path / "profiles" / "synthetic"
    target.mkdir(parents=True)
    archive = tmp_path / "outputs" / "report_public"
    part = archive / "markdown" / "out.md"
    part.parent.mkdir(parents=True)
    part.write_text("本期风阀。")
    job = "909909909909"
    state = {"风阀": "budget"}
    with capture() as data:
        record(
            "summary",
            "第一章",
            "本期风阀。",
            {
                "audit": tc.counts(state),
                "states": state,
                "source": "S",
                "scope": "T",
                "start": None,
                "end": None,
            },
        )
    save(target, job, archive, data, {"body": part})
    assert tuple(archive.glob(".*")) == ()
    (stored,) = (tmp_path / "data" / "computed").glob("*/terminology-receipts/" + job + ".json")
    assert not stored.is_relative_to(archive)
    one = read(target, job, archive, part)["summary"]
    assert one["paragraph"] == digest("本期风阀。") and one["states"] == [["风阀", "budget"]]
    assert "本期风阀" not in stored.read_text()
    part.write_text("被替换的是另一份内容")
    with pytest.raises(ValueError, match="不是当前成品"):
        read(target, job, archive, part)


def test_archive_api_only_rechecks_the_unchanged_authorized_paragraph(tmp_path, monkeypatch):
    import json

    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    from terminator.analysis.metrics._query_plan import build_metric_definitions
    from terminator.api import report_terminology_routes as routes
    from terminator.api.archive_selection import select_archive
    from terminator.config.profile import read_profile
    from terminator.report_history import write_manifest

    profile = tmp_path / "profiles" / "public_demo"
    profile.mkdir(parents=True)
    raw = {
        "id": "chapter_demo",
        "module": "chapter_summary",
        "chapter_id": "chapter_title",
        "verify_terms": True,
        "terminology_max_raw": 0,
    }
    data = {"engine": "elasticsearch", "es_index": "authorized"}
    for name, value in {"data": data, "metrics": {"metrics": [raw]}, "report": {}}.items():
        (profile / f"{name}.json").write_text(json.dumps(value))
    cfg = read_profile(str(profile))
    scoped = sc.bind_scope(
        {"data_profile": cfg["data"], "es_index": "authorized"},
        build_metric_definitions(cfg["metrics"]["metrics"])["chapter_demo"],
    )
    outputs = tmp_path / "outputs"
    archive = outputs / "report_synthetic"
    file = archive / "docx" / "chapter.docx"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"stable-synthesis")
    job = "909909909907"
    write_manifest(
        archive, profile=profile.name, outputs={"docx": file}, extra={"mock": False, "job_id": job}
    )
    states = {"冷机": "tag_hit", "塔扇": "budget"}
    with capture() as entries:
        record(
            "chapter_demo",
            "chapter_title",
            "只含已生成段落",
            {
                "audit": {**tc.counts(states), "available": True},
                "states": states,
                "source": "OLD-VIEW",
                "scope": scoped.stamp,
                "start": None,
                "end": None,
            },
        )
    save(profile, job, archive, entries, {"docx": file})
    options = {
        "archive": archive.name,
        "kind": "docx",
        "filename": file.name,
        "version": select_archive(outputs, profile.name, archive.name, "docx", file.name)[0].version,
    }
    queried = Mock(return_value={"count": 1})
    view = "OLD-VIEW"

    @contextmanager
    def counter(_, bound, *, expected):
        assert bound.stamp == scoped.stamp
        if expected != view:
            raise ValueError("不同版本")
        yield SimpleNamespace(count=queried), view

    permitted = True

    def allow(cfg):
        assert cfg["es_index"] == "authorized"
        if not permitted:
            raise HTTPException(403, "已撤权")

    @contextmanager
    def connection(_):
        yield object()

    monkeypatch.setattr(routes, "verify_saved_source", allow)
    monkeypatch.setattr(routes, "current_counter", counter)
    monkeypatch.setattr(routes, "create_es_client", connection)
    app = FastAPI()
    app.include_router(routes.router(profile.parent, outputs))
    url = f"/api/profiles/{profile.name}/report-terminology"
    with TestClient(app) as api:
        before = api.get(url, params=options)
        assert before.is_success and before.json()[0]["canRecheck"], before.text
        assert "冷机" not in before.text and "OLD-VIEW" not in before.text
        answer = api.post(url, params=options, json={"metric": "chapter_demo"})
        assert answer.is_success and answer.json()["audit"]["tag_checked"] == 2, answer.text
        assert queried.call_count == 1
        assert api.get(url, params=options).json() == before.json()
        permitted = False
        assert api.post(url, params=options, json={"metric": "chapter_demo"}).status_code == 403
        permitted, view = True, "CURRENT"
        assert api.post(url, params=options, json={"metric": "chapter_demo"}).status_code == 409
    assert queried.call_count == 1 and file.read_bytes() == b"stable-synthesis"
