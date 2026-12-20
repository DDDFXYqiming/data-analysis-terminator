from __future__ import annotations

import copy
import importlib

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from scripts.seed_cross_ledger_sample import (
    FIRST, FIRST_SHEET, INTRO_SECTION, PROFILE, SECOND_SHEET, fixture_parts,
)
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile
from terminator.render.cross_ledger_route import project_cross_rows, validate_cross_ledger_layout
from terminator.render.ledger_directory import SheetAudit
from terminator.render.xlsx_ledger import render_ledger

APP = importlib.import_module("terminator.api.app")


def _blocks(parts, section="cross"):
    return parts["render"]["content_templates"]["sections"][section]["blocks"]


def _route(block, mode, sheet, **opts):
    block.update(ledger_sheet=sheet, ledger_only=mode=="ledger", cross_ledger={"mode": mode, **opts})


def test_reversible_guard_blocks_only_this_targets_cross_section_prose_and_ambiguity(tmp_path, monkeypatch):
    parts = fixture_parts()
    profile = tmp_path / "profiles" / PROFILE
    profile.mkdir(parents=True)
    write_profile(profile, parts)
    monkeypatch.setattr(APP, "PROFILES_DIR", profile.parent)
    monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
    original = copy.deepcopy(parts)
    _route(_blocks(parts)[0], "ledger", FIRST_SHEET)
    with TestClient(APP.create_app()) as client:
        url = f"/api/profiles/{PROFILE}"
        bad = client.put(url, json={"render": parts["render"]})
        assert bad.status_code == 400 and all(name in bad.text for name in (INTRO_SECTION, FIRST, FIRST_SHEET))
        assert read_profile(str(profile))["render"] == original["render"]
        # An invalid imported/legacy configuration must not reach data access or queue a formal job.
        write_profile(profile, {"render": parts["render"]})
        run = client.post("/api/reports/run", json={"profile": PROFILE})
        assert run.status_code == 400 and INTRO_SECTION in run.text
        write_profile(profile, {"render": original["render"]})
        _route(_blocks(parts)[0], "both", FIRST_SHEET)
        _route(_blocks(parts)[1], "ledger", SECOND_SHEET)
        good = client.put(url, json={"render": parts["render"]})
        assert good.status_code == 200, good.text
        assert read_profile(str(profile))["render"] == parts["render"]
        assert _blocks(parts, "intro") == _blocks(original, "intro")
        moved = copy.deepcopy(parts)
        _route(_blocks(moved)[0], "ledger", FIRST_SHEET)
        same = dict(_blocks(original)[0])
        _blocks(moved).append(same)
        with pytest.raises(ValueError, match="同名目标"):
            validate_cross_ledger_layout(moved["report"], moved["render"])
        _blocks(moved, "intro")[:] = [_blocks(original, "intro")[1]]
        # The already dangling reference in another chapter must not be captured.
        moved["report"]["chapters"].append({"id": "two", "sections": [{"id": "other", "title": "其他章节"}]})
        moved["render"]["content_templates"]["sections"]["other"] = {"blocks": [_blocks(original, "intro")[0]]}
        validate_cross_ledger_layout(moved["report"], moved["render"])
        _route(_blocks(moved)[1], "ledger", FIRST_SHEET.swapcase())
        with pytest.raises(ValueError, match="重名"):
            validate_cross_ledger_layout(moved["report"], moved["render"])


def test_actual_workbook_separate_range_typed_labels_and_receipt(tmp_path):
    cfg = fixture_parts()
    parent_a = {"key": "01", "doc_count": 5, "kind_counts":
                {"doc_count_error_upper_bound": 0, "sum_other_doc_count": 0,
                 "buckets": [{"key":"001","doc_count": 3}, {"key":"002","doc_count": 2}]}}
    parent_b = {"key": "02", "doc_count": 0, "kind_counts":
                {"doc_count_error_upper_bound": 0, "sum_other_doc_count": 0, "buckets": [{"key": "004", "doc_count": 0}]}}
    data = {"buckets": [parent_a, parent_b], "nested_bucket_coverage": {"sum_other_doc_count": 1,
                                                                     "doc_count_error_upper_bound": 0}}
    first = _blocks(cfg)[0]
    _route(first, "both", FIRST_SHEET, labels={"outer": "月份和时段", "count": "数量"}, unit="件")
    first["page_rows"] = 2
    expected = [["01", "001", 3, 60], ["01", "002", 2, 40], ["02", "004", 0, None]]
    audit = SheetAudit(FIRST_SHEET,"first")
    columns, rows = project_cross_rows(data, first, audit)
    assert [[r[k] for k in ("outer","inner","count","share")] for r in rows] == expected
    assert [c["label"] for c in columns] == ["月份和时段", "类别", "数量（件）", "组内占比（%）"]
    assert audit.upstream == "limited" and audit.returned == 3 and audit.remaining == 0
    dest = tmp_path / "actual.xlsx"
    receipt = []
    render_ledger({"metric_results": {"first": data}}, cfg["render"], dest, full_profile=cfg, receipt=receipt)
    with dest.open("rb") as f:
        book = load_workbook(f)
        assert book.sheetnames == ["目录", FIRST_SHEET, FIRST_SHEET + " (续2)"]
        assert list(book[FIRST_SHEET].values)[1:] == list(map(tuple, expected[:2]))
        assert list(book[FIRST_SHEET + " (续2)"].values)[1:] == [tuple(expected[2])]
        assert book[FIRST_SHEET]["B2"].data_type == "s" and book[FIRST_SHEET]["D2"].data_type == "n"
        assert '%' in book[FIRST_SHEET]["D2"].number_format
        assert "数量单位：件" in book[FIRST_SHEET]["C1"].comment.text
        links = [r[0].hyperlink.location for r in list(book["目录"].rows)[1:]]
        assert links == ["'O''Brien 交叉数据'!A1", "'O''Brien 交叉数据 (续2)'!A1"]
    assert receipt == [{"table":FIRST_SHEET,"metric":"first","source":"buckets[].kind_counts.buckets",
                        "returned":3,"filtered":3,"written":3,"remaining":0,"upstream":"limited",
                        "implicitLimit":False,"pages":2}]
    _route(first,"both",FIRST_SHEET,limit=1)
    audit = SheetAudit(FIRST_SHEET,"first")
    assert len(project_cross_rows(data,first,audit)[1]) == 1 and audit.remaining == 2
    with pytest.raises(ValueError, match="找不到子分组"):
        project_cross_rows(data, {**first,"sub_name":"key_changed"})


def test_missing_and_exact_nested_coverage_do_not_claim_business_full():
    cfg = fixture_parts()
    first = _blocks(cfg)[0]
    _route(first, "both", FIRST_SHEET, unit=None)
    data = {"buckets": []}
    aud = SheetAudit(FIRST_SHEET, "first")
    assert project_cross_rows(data, first, aud)[1] == []
    assert aud.upstream == "unknown" and aud.returned == 0
    assert project_cross_rows(data, first)[0][2] == {"key": "count", "label": "数量"}
    data["nested_bucket_coverage"] = {"sum_other_doc_count": 0, "doc_count_error_upper_bound": 0}
    aud = SheetAudit(FIRST_SHEET, "first")
    assert project_cross_rows(data, first, aud)[1] == []
    assert aud.upstream == "declared" and "不推断" in aud.notes[0]
    with pytest.raises(ValueError, match="未取得"):
        project_cross_rows({"items": [{"key":"other", "count":500}]}, first)
