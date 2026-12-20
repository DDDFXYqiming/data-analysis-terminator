"""Constrained review and explicit same-key, same-version evidence for report paragraphs."""

from copy import deepcopy
import json

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from terminator.analysis.metrics.result_contract import column
from terminator.analysis.metrics.standalone.result_projection import project_declared
from terminator.api import evidence_paragraph_review as review_api
from terminator.api.evidence_paragraph_review import checked_reply
from terminator.config.fact_references import prose_metric_ids
from terminator.render.cross_ledger_route import configured_number_refs, evidence_sheets, validate_cross_ledger_layout
from terminator.render.evidence_paragraphs import evaluate, model_basis, paragraph_copy, preview, review_for


def block(**more):
    return {"type": "evidence_paragraphs", "metric": "paired", "rows": "rows", "rank_by": "current",
            "object_keys": ["ref"], "top": 10, "prior_field": "prior", "base_field": "n", "minimum_base": 2,
            "paragraph_text": "{row.ref} 本期 {row.current}；{table_ref:对象对照}。",
            "zero_text": "{row.ref} 真实零 {row.current}。", "model_fields": ["current", "delta"],
            "model_direction_field": "delta", "model_scope_fields": ["period"], **more}


def row(ref="001", current=5, prior=2, n=3, delta=3, period="2026-03"):
    return {"ref": ref, "current": current, "prior": prior, "n": n, "delta": delta, "period": period, "kind": "报警"}


def result(rows):
    return {"rows": rows, "complete": True, "rowset_coverage": {"rows": "complete"}}


def opts():
    return {"titles": {("table", "对象对照"): 1}, "numbering_enabled": True}


def test_exclusive_prior_low_base_and_real_zero_use_existing_reference_resolver():
    cfg = block()
    rows = [row("001", 5, None, 0), row("002", 4, 2, 1), row("003", 0, 1, 3), row("004", 6)]
    got = evaluate(cfg, result(rows)).paragraphs
    assert [(x.data["row"]["ref"], x.phase) for x in got] == [
        ("004", "ready"), ("001", "no_prior"), ("002", "low_base"), ("003", "ready")]
    out = preview(cfg, result(rows), fetched=True, **opts())
    assert len(out["modelCandidates"]) == 2
    assert "正式生成时编号" in out["paragraphs"][0]
    assert "可比" in out["paragraphs"][1] and "分母" in out["paragraphs"][2]
    assert out["paragraphs"][3] == "003 真实零 0。"
    assert list(configured_number_refs(cfg)) == [("table", "对象对照")]
    assert "引用不符" in paragraph_copy(got[0], "paired", titles={}, numbering_enabled=True)["text"]
    cfg["phase_action"] = {"no_prior": "block"}
    assert evaluate(cfg, result(rows)).block


def test_hidden_incomplete_object_does_not_inflate_published_counts_or_change_rank():
    cfg = block(lead_text="可见 {layout.shown}，参与 {layout.ranked}。", tail_text="以上 {layout.shown}。",
                phase_action={"no_prior": "hide"})
    rows = [row("001", 8, None, 5), row("002", 7, 3, 4)]
    output = evaluate(cfg, result(rows))
    assert [paragraph.slot for paragraph in output.paragraphs] == ["evidence:lead", "evidence:2", "evidence:tail"]
    assert [paragraph.data["layout"]["shown"] for paragraph in output.paragraphs] == [1, 1, 1]
    assert output.paragraphs[1].data["layout"]["rank"] == 2


def test_locked_confirmed_same_period_and_version_only_never_in_model_facts():
    cfg = block(aux_evidence_metric="manual", aux_evidence_keys=["period", "kind", "ref"],
                aux_evidence_fields=["review", "source_version"],
                paragraph_text="{row.ref}：{human.review}；底表版本 {human.source_version}，当前 {row.current}。")
    current = row()
    useful = {"period": "2026-03", "kind": "报警", "ref": "001", "source_version": 4,
              "locked": True, "evidence_state": "已核定", "fact_basis": "correct", "evidence_ref": "correct",
              "review": "只显示在本报告的人工核定", "cause": "不允许的文本"}
    material = {"status": "ok", "source_version": 4, "rowset_coverage": {"rows": "complete"}, "rows": [useful]}
    assert list(prose_metric_ids(cfg)) == ["manual"]
    one = evaluate(cfg, result([current]), auxiliary=material).paragraphs[0]
    assert "只显示在本报告的人工核定" in paragraph_copy(one, "paired")["text"]
    proof = model_basis(cfg, one)
    assert [f["field"] for f in proof["facts"]] == ["current", "delta"]
    assert "只显示在" not in str(proof)
    for wrong in ({"locked":False}, {"evidence_ref":"older"}, {"source_version":3}, {"period":"2026-02"},
                  {"evidence_state":"已锁定内容待重新核对"}):
        changed = {**material, "rows": [{**useful, **wrong}]}
        candidate = evaluate(cfg, result([current]), auxiliary=changed).paragraphs[0]
        assert candidate.phase == "unconnected"
        assert model_basis(cfg, candidate) is None
    duplicate = {**material, "rows":[useful, useful]}
    assert evaluate(cfg,result([current]),auxiliary=duplicate).paragraphs[0].phase == "unconnected"


def test_model_structure_and_manual_proof_expiration_are_separate():
    cfg = block()
    first = evaluate(cfg, result([row()])).paragraphs[0]
    basis = model_basis(cfg, first)
    valid = {"subject": basis["subject"], "evidence": ["F1", "F2"], "direction": "increase",
             "hypothesis": "可核对是否来自运行记录调整"}
    for patch in ({"subject":"other"}, {"evidence":["F1"]}, {"direction":"decrease"}, {"hypothesis":"<tag>"}):
        with pytest.raises(ValueError):
            checked_reply(json.dumps({**valid, **patch}), basis)
    approved = checked_reply(json.dumps(valid), basis)
    assert review_for(cfg, first)[1] is None
    cfg["model_reviews"] = {basis["subject"]:{"basis":basis["basis"],"hypothesis":approved}}
    assert review_for(cfg, first)[1] == approved
    for changed in (row(delta=4), row(period="2026-04")):
        current = evaluate(deepcopy(cfg), result([changed])).paragraphs[0]
        assert current.subject == first.subject and review_for(cfg,current)[1] is None



def test_generated_worksheet_identity_tracks_rename_not_plain_text_and_rejects_orphan():
    identity = "a" * 32
    cfg = block(paragraph_text="同名手写：原值；参见{sheet_ref:" + identity + "}，{row.current}。")
    chart = {"type": "chart", "title": "对象图", "delivery_mode": "ledger", "ledger_only": True,
             "metric": "paired", "chart_type": "bar", "rows": "rows", "label": "ref", "value": "current",
             "ledger_sheet": "原值", "delivery_sheet_ref_id": identity}
    data = result([row()])
    sections = {"s": {"blocks": [chart, cfg]}}
    report = {"chapters": [{"id": "c", "sections": [{"id": "s", "title": "逐项"}]}]}
    render = {"content_templates": {"sections": sections}}
    validate_cross_ledger_layout(report, render)
    candidate = evaluate(cfg, data).paragraphs[0]
    names = evidence_sheets(sections, lambda key: data)
    assert "Excel 工作表「原值」" in paragraph_copy(candidate, "paired", sheets=names)["text"]
    chart["ledger_sheet"] = "新值"
    names = evidence_sheets(sections, lambda key: data)
    assert "同名手写：原值；参见Excel 工作表「新值」" in paragraph_copy(candidate, "paired", sheets=names)["text"]
    assert not evidence_sheets(sections, lambda key: result([]))
    assert paragraph_copy(candidate, "paired", sheets={})["issues"]
    chart["delivery_mode"] = "hidden"
    with pytest.raises(ValueError, match="Excel 引用已失效"):
        validate_cross_ledger_layout(report, render)


def test_review_endpoint_rejects_real_unknown_projection_even_with_old_confirmed_basis(tmp_path, monkeypatch):
    columns = dict(ref=column("string", group=True), current=column("integer", "条"), delta=column("integer", "条"))
    upstream = {"items": [row()]}
    unknown = project_declared(upstream, "items", columns, "raw", {})
    complete = project_declared({**upstream, "rowset_coverage": {"items": "complete"}}, "items", columns, "raw", {})
    assert unknown["status"] == "unknown" and unknown["complete"] is None and unknown["rows"] == complete["rows"]

    cfg = block(prior_field=None, base_field=None, model_scope_fields=[],
                paragraph_text="{row.ref} 本期 {row.current}。")
    accepted = model_basis(cfg, evaluate(cfg, complete).paragraphs[0])
    cfg["model_reviews"] = {accepted["subject"]: {"basis": accepted["basis"], "hypothesis": "先前确认的假设"}}
    assert review_for(cfg, evaluate(cfg, complete).paragraphs[0])[1]
    previewed = preview(cfg, unknown, fetched=True)
    assert previewed["paragraphs"] == ["001 本期 5。"] and not previewed["modelCandidates"]
    assert any("没有完整性证明" in note for note in previewed["notes"])
    assert not review_for(cfg, evaluate(cfg, unknown).paragraphs[0])[1]

    profile = tmp_path / "safe"
    profile.mkdir()
    saved = {"data": {"engine": "duckdb"},
             "metrics": {"metrics": [{"id": "paired", "module": "result_projection",
                                      "projection_columns": [{"key": key, **value} for key, value in columns.items()]}]},
             "render": {"content_templates": {"sections": {"s": {"blocks": [cfg]}}}},
             "report": {"chapters": [{"sections": [{"id": "s", "renderer": "table_section"}]}]}}
    monkeypatch.setattr(review_api, "read_profile", lambda _: saved)
    monkeypatch.setattr(review_api, "metric_requirements_from_profile", lambda _: None)

    class SavedResults:
        def __init__(self, *args):
            pass
        def key(self):
            return "current"
        def load(self, key):
            return {"paired": unknown}

    def no_model():
        pytest.fail("unknown projection must not reach the model client")

    monkeypatch.setattr(review_api, "ResultStore", SavedResults)
    monkeypatch.setattr(review_api, "service", no_model)
    app = FastAPI()
    app.include_router(review_api.router(lambda: tmp_path, lambda _: "same", lambda: None))
    for action in ("retry", "confirm"):
        response = TestClient(app).post("/api/profiles/safe/evidence-paragraph-review",
            json={"section": "s", "index": 0, "subject": accepted["subject"], "basis": accepted["basis"],
                  "action": action, "proposal": "unused-confirmation"})
        assert response.status_code == 409, response.text
        assert "完整性证明" in response.json()["detail"]
