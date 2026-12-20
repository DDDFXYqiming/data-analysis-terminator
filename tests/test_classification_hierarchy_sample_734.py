from __future__ import annotations

import importlib
import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest
from docx import Document
from fastapi.testclient import TestClient
from lxml import html
from openpyxl import load_workbook

from scripts.seed_classification_hierarchy_sample import PROFILE, ROOT, install, write_csv
from terminator.agent_core import TerminatorAgent
from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.scope_metrics import scope_share
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile
from terminator.data import dataset

APP = importlib.import_module("terminator.api.app")
A, B, C, U = "A10 · 设施", "B10 · 导航", "C10 · 协助", "一级未映射"
S1, S2, S4 = "S1 · 状态查询", "S2 · 操作辅导", "S4 · 状态查询"


def check_results(data, version, top=1):
    total = {1: 13, 2: 18}[version]
    expected = {A: 7 if version == 1 else 11, B: 4 if version == 1 else 5, C: 1, U: 1}
    board = data["primary_board"]["ranking"]
    assert [(r["key"], r["rank"], r["value"]) for r in board] == [
        (A, 1, expected[A]), (B, 2, expected[B]), (C, 3, 1), (U, 3, 1)]
    regions = {(r["group"], r["key"]): (r["rank"], r["value"]) for r in data["primary_regions"]["rows"]}
    assert regions[(A, "北区")] == (1, 6 if version == 1 else 9)
    assert regions[(A, "南区")] == (2, 1 if version == 1 else 2)
    assert (A, "东区") not in regions
    months = {(r["parent"], r["key"]): (r["numerator"], r["denominator"], r["pct"])
              for r in data["primary_months"]["rows"]}
    assert months[("2026-01", A)] == pytest.approx((4, 6, 200/3))
    assert months[("2026-02", A)] == pytest.approx((3, 7, 300/7))
    assert months[("2026-01", U)] == pytest.approx((1, 6, 100/6))
    if version == 2:
        assert months[("2026-03", A)] == (4, 5, 80)
    coverage = {(r["key1"], r["key2"], r["key3"]): (r["state"], r["confirmed_count"])
                for r in data["primary_coverage"]["rows"]}
    assert coverage[("2026-01", "东区", A)] == ("zero", 0)
    assert coverage[("2026-02", "南区", A)] == ("missing_report", None)
    assert coverage[("2026-02", "东区", A)] == ("unopened", None)
    assert coverage[("2026-01", "北区", U)] == ("unlisted", None)
    if version == 2:
        assert coverage[("2026-03", "北区", C)] == ("zero", 0)
    assert data["primary_coverage"]["summaryRows"][0]["confirmed_total"] is None
    secondary = data["secondary_all"]["rows"]
    assert sum(r["numerator"] for r in secondary) == total
    assert sum(r["numerator"] for r in secondary if r["parent"] == A) == expected[A]
    keys = {(r["parent"], r["key"]): r["numerator"] for r in secondary}
    assert keys[(A, S1)] == 3 and keys[(B, S4)] == (3 if version == 1 else 4)
    assert keys[(A, "二级未映射")] == (1 if version == 1 else 2)
    assert keys[(C, "二级未映射")] == keys[(A, "二级未填")] == keys[(B, "明确非命中")] == 1
    head = data["secondary_head"]
    summaries = {r["parent"]: r for r in head["headRows"]}
    a = summaries[A]
    hits = 5 if version == 1 else 8
    lead = hits if top == 2 else 3 if version == 1 else 5
    assert [a[k] for k in ("top_n", "head_amount", "all_amount", "hit_amount", "all_pct", "hit_pct")] == pytest.approx(
        [top, lead, expected[A], hits, lead*100/expected[A], lead*100/hits])
    assert summaries[C]["all_pct"] == 0 and summaries[C]["hit_pct"] is None
    assert summaries[C]["hit_amount"] == 0 and summaries[C]["all_amount"] == 1
    main_key = S1 if version == 1 else S2
    assert [(r["parent"], r["key"]) for r in head["headItems"] if r["rank"] == 1] == [(A, main_key), (B, S4)]


def verify_artifacts(paths: dict[str, Path], version: int, top: int):
    book = load_workbook(paths["xlsx"])
    headers = ("一级累计排名", "一级地区排名全量", "一级月度份额", "一级期望维度",
               "二级完整分布", "头部合计与占比", "主要二级主题")
    assert set(book.sheetnames) == {"目录", *headers}
    links = {}
    for row in list(book["目录"].rows)[1:]:
        if row[0].hyperlink:
            sheet, coord = row[0].hyperlink.location.rsplit("!", 1)
            assert book[sheet[1:-1]][coord].value is not None
            links[sheet[1:-1]] = row[6].value
    assert links == {name: book[name].max_row - 1 for name in headers}
    assert next(r for r in book["一级累计排名"].values if r[1] == A) == (1, A, 7 if version == 1 else 11)
    refs = {(r[0], r[1], r[2]): r for r in list(book["一级期望维度"].values)[1:]}
    assert refs[("2026-01", "东区", A)][4:] == (0, "已开办且已报，真实零")
    assert refs[("2026-02", "南区", A)][4:] == (None, "已开办、缺报")
    assert refs[("2026-02", "东区", A)][4:] == (None, "未开办")
    secondary = list(book["二级完整分布"].values)[1:]
    assert sum(r[2] for r in secondary) == (13 if version == 1 else 18)
    head = {r[0]: r[1:] for r in list(book["头部合计与占比"].values)[1:]}
    hit, full = (5, 7) if version == 1 else (8, 11)
    lead = hit if top == 2 else 3 if version == 1 else 5
    assert head[A][:4] == (top, lead, full, hit)
    assert [head[A][4], head[A][5]] == pytest.approx([100*lead/full, 100*lead/hit])
    assert all('%' in c.number_format for c in book['头部合计与占比'][2][5:])
    assert head[C][-2:] == (0, None)
    assert [r[2] for r in secondary] == sorted((r[2] for r in secondary), reverse=True)
    head_items = list(book["主要二级主题"].values)[1:]
    assert (B, 1, S4) in [r[:3] for r in head_items]
    assert [r[2:4] for r in head_items if r[0] == A] == (
        [(S1, 3), (S2, 2)][:top] if version == 1 else [(S2, 5), (S1, 3)][:top])
    assert sum(1 for r in book["一级月度份额"].values if r[0] == "2026-03") == (2 if version == 2 else 0)
    book.close()

    formatted = [A, str(top), str(lead), str(full), str(hit), f"{lead/full:.2%}", f"{lead/hit:.2%}"]
    html_rows = [[c.text_content().strip() for c in t.xpath("./td")] for t in html.parse(str(paths["html"])).xpath("//table//tr")]
    word_rows = [[c.text.strip() for c in r.cells] for t in Document(paths["docx"]).tables for r in t.rows]
    for rows in (html_rows, word_rows):
        assert formatted in rows
        assert [C, str(top), "0", "1", "0", "0.00%", "—"] in rows
        assert ["2026-01", "东区", A, "0", "0", "已开办且已报，真实零"] in rows
        assert ["2026-02", "南区", A, "—", "—", "已开办、缺报"] in rows
        assert ["2026-02", "东区", A, "—", "—", "未开办"] in rows
    markdown = paths["md"].read_text()
    assert "| " + " | ".join(formatted) + " |" in markdown


def test_sample_exact_hierarchy_true_zero_two_denominators_and_append(tmp_path, monkeypatch):
    profile = tmp_path / "profiles" / PROFILE
    shutil.copytree(ROOT, profile)
    monkeypatch.setattr(APP, "PROFILES_DIR", profile.parent)
    monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
    v1 = install(profile)
    assert (v1["version"], v1["rowCount"]) == (1, 23)
    cfg = read_profile(str(profile))
    head = next(m for m in cfg["metrics"]["metrics"] if m["id"] == "secondary_head")
    change = head | {"share_group_top_n": 2}
    next_csv = tmp_path / "next.csv"
    write_csv(next_csv, next_month=True)

    with TestClient(APP.create_app()) as client:
        def results(version):
            response = client.get("/api/reports/preview", params={"profile": PROFILE, "refresh": "true"})
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["mock"] is False and body["dataset"]["version"] == version
            data = {b["metric"]: b["data"] for c in body["chapters"] for s in c["sections"]
                    for b in s["blocks"] if b.get("metric")}
            assert len(data) == 6 and all(not d.get("_error") for d in data.values()), data
            return data

        check_results(results(1), 1)
        trial = client.post("/api/metrics/preview", json={"profile": PROFILE, "metric": change})
        assert trial.status_code == 200 and trial.json()["mock"] is False, trial.text
        trial_head = trial.json()["data"]["headRows"][0]
        assert (trial_head["head_amount"], trial_head["all_amount"], trial_head["hit_amount"]) == (5, 7, 5)
        head.update(change)
        write_profile(profile, {"metrics": cfg["metrics"]})
        check_results(results(1), 1, 2)
        def verify_generated(version):
            output = TerminatorAgent().generate_report(tmp_path / f"v{version}", profile_path=str(profile))
            verify_artifacts({"md": output["markdown"], "html": output["html"],
                              "docx": output["docx"], "xlsx": output["ledger"]}, version, 2)

        verify_generated(1)
        v2 = dataset.import_local(profile, cfg["data"], next_csv, replace=False, expected=1)["dataset"]
        assert (v2["version"], v2["rowCount"]) == (2, 34)
        check_results(results(2), 2, 2)
        verify_generated(2)
        assert install(profile)["version"] == 2


def test_opt_in_deterministic_head_zero_and_incomplete_preserve_old_contract():
    base = {"share_key_field": "topic", "share_parent_field": "category", "share_amount_field": "amount",
            "share_filter_field": "state", "share_filter_values": "hit"}
    source = {"complete": True, "approximate": False, "items": [
        {"item": "b", "parent": "x", "value": 2, "filter_value": "hit"},
        {"item": "a", "parent": "x", "value": 2, "filter_value": "hit"},
        {"item": "residual", "parent": "x", "value": 4, "filter_value": "unmapped"},
        {"item": "a", "parent": "y", "value": 1, "filter_value": "hit"},
        {"item": "empty", "parent": "z", "value": 0, "filter_value": "no"},
        {"item": "nohit", "parent": "r", "value": 3, "filter_value": "no"},
        {"item": "missing", "parent": "m", "value": None, "filter_value": "hit"},
        {"item": "has_value", "parent": "m", "value": 2, "filter_value": "unmapped"},
    ]}
    old = scope_share(base, source)
    old_shape = describe("scope_share", base)
    assert set(old_shape["rowSets"]) == {"rows"}
    assert list(old) == ["scopeSeries", "labels", "scope", "rows", "status", "allTotal", "selectedTotal", "groups", "listed"]
    assert [(r["parent"], r["key"], r["numerator"], r["denominator"]) for r in old["rows"]] == [
        ("x", "a", 2, 14), ("x", "b", 2, 14), ("y", "a", 1, 14), ("m", "missing", None, 14)]
    new = base | {"share_group_top_n": 1}
    out = scope_share(new, source)
    assert {k: v for k, v in out.items() if k in old} == old
    assert [(r["parent"], r["key"]) for r in out["headItems"]] == [("x", "a"), ("y", "a")]
    head = {r["parent"]: r for r in out["headRows"]}
    assert [head["x"][k] for k in ("head_amount", "all_amount", "hit_amount", "all_pct", "hit_pct")] == [2, 8, 4, 25, 50]
    assert (head["r"]["all_pct"], head["r"]["hit_pct"]) == (0, None)
    assert (head["z"]["all_pct"], head["z"]["hit_pct"]) == (None, None)
    assert head["m"]["head_amount"] is None and head["m"]["all_pct"] is None
    limited = scope_share(new | {"share_top_n": 1}, source)
    assert len(limited["rows"]) == 1 and limited["headRows"] == out["headRows"]
    partial = scope_share(new, source | {"complete": False})
    assert partial["status"] == "incomplete" and partial["headRows"] == partial["headItems"] == []
    description = describe("scope_share", new)
    for name in ("headRows", "headItems"):
        assert set(description["rowSets"][name]) == set(out[name][0])
    with pytest.raises(ValueError, match="指定父组"):
        scope_share(new | {"share_parent_field": None}, source)
    bad = source | {"items": [dict(item="a", parent="x", value=-1, filter_value="no")]}
    assert scope_share(base, bad)["allTotal"] == -1
    with pytest.raises(ValueError, match="非负"):
        scope_share(new, bad)


def test_real_es_parent_heads_respect_the_allowed_snapshot():
    url = os.getenv("DAT_TEST_ES_URL")
    if not url:
        pytest.skip("set DAT_TEST_ES_URL for real Elasticsearch parity")
    from elasticsearch import Elasticsearch
    from elasticsearch.helpers import bulk
    from terminator.analysis.metrics.execution import execute_metrics

    index = "dat-734-heads-" + uuid4().hex
    types = dict(topic="keyword", parent="keyword", tag="keyword", account="keyword", amount="integer")
    cfg = dict(engine="elasticsearch", es_index=index, field_types=types,
               row_filters=[dict(field="account", op="eq", value="allowed")])
    rows = [("same", "x", "hit", "allowed", 4), ("tail", "x", "hit", "allowed", 3),
            ("unmapped", "x", "no", "allowed", 1), ("same", "y", "hit", "allowed", 2),
            ("same", "y", "hit", "outside", 1000), ("residual", "z", "no", "allowed", 1)]
    share = dict(id="s", module="scope_share", share_key_field="topic", share_parent_field="parent",
                 share_amount_field="amount", share_filter_field="tag", share_filter_values="hit",
                 share_group_top_n=1)
    with Elasticsearch(url) as es:
        es.indices.create(index=index, settings={"number_of_replicas": 0},
                          mappings={"properties": {key: {"type": kind} for key, kind in types.items()}})
        try:
            bulk(es, [{"_index": index, "_source": dict(zip(types, row, strict=True))} for row in rows], refresh=True)
            metric = execute_metrics(es, ("s",), [share], {"data_profile": cfg, "es_index": index})["s"]
            assert [(r["parent"], r["key"], r["head_amount"]) for r in metric["headItems"]] == [
                ("x", "same", 4), ("y", "same", 2)]
            head = {r["parent"]: r for r in metric["headRows"]}
            assert (head["x"]["all_amount"], head["x"]["hit_amount"]) == (8, 7)
            assert (head["y"]["all_amount"], head["y"]["hit_amount"]) == (2, 2)
            assert (head["z"]["hit_amount"], head["z"]["all_pct"], head["z"]["hit_pct"]) == (0, 0.0, None)
        finally:
            es.indices.delete(index=index)
