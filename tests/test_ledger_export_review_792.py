from copy import deepcopy

from openpyxl import load_workbook
import pytest

from terminator.analysis.metrics.standalone.multidimensional_breakdown import Module
from terminator.config.schema import MetricDefinition
from terminator.render.ledger_directory import SheetAudit
from terminator.render.xlsx_ledger import preview_sheet, render_ledger
from terminator.report_findings import recorded_review, summarize


def block(columns=None, **options):
    return {"sheet_name": "旧明细表", "rows": "detail_rows", "columns": columns or [
        {"key": "name", "label": "编号"},
        {"key": "share_in_level1_pct", "label": "所属一级占比"},
    ], **options}


def render(data, sheet, file, receipt=None, **options):
    return render_ledger({"metric_results": {"m": data}}, {
        "ledger_directory": False, "ledgers": {"source": {"metric": "m", "sheets": [sheet]}}, **options,
    }, file, receipt=receipt)


def test_wrong_binding_preview_diagnoses_and_formal_generation_stops_even_without_directory(tmp_path):
    data = {"detail_rows": [{"name": "001", "share_pct": 0}]}
    audit = SheetAudit("旧明细表", "m", preview=True)
    assert preview_sheet(data, block(), audit)[1] == [["001", ""]]
    assert all(s in audit.column_error for s in ("旧明细表", "第 2 列", "所属一级占比", "指标「m」",
                                                "detail_rows", "share_in_level1_pct", "share_pct"))
    error = audit.column_checks[0]
    assert error["status"] == "missing" and error["missing"] == 1
    assert error["candidates"][0] == "share_pct"
    path = tmp_path / "no.xlsx"
    checks = []
    with pytest.raises(ValueError, match="完全找不到此键"):
        render(data, block(), path, checks)
    assert checks == [] and not path.exists()


def test_counts_per_configured_sheet_and_continuations_read_from_real_file(tmp_path):
    columns = [{"key": k, "label": k} for k in ("name", "share_pct", "maybe", "empty")]
    rows = [
        {"name": f"{i:04d}", "share_pct": 0 if not i else 5, "count": 0 if i == 519 else 1, "empty": None,
         **({"maybe": 0} if i == 0 else {})}
        for i in range(520)
    ]
    data = {"detail_rows": rows, "rowset_coverage": {"detail_rows": "limited"}}
    spec = block(columns, page_rows=240, row_filter={"key": "count", "op": "gte", "value": 1})
    audit = SheetAudit("旧明细表", "m", preview=True)
    header, preview = preview_sheet(data, spec, audit)
    assert len(preview) == 500 and audit.available == 519 and audit.returned == 520
    assert audit.remaining == 19 and audit.implicit_limit and audit.can_expand and audit.upstream == "limited"
    states = {c["key"]: c for c in audit.column_checks}
    assert states["maybe"]["status"] == "partial" and states["maybe"]["missing"] == 518 and states["maybe"]["zeros"] == 1
    assert states["empty"]["status"] == "all_null" and states["empty"]["nulls"] == 519
    assert states["share_pct"]["status"] == "present" and states["share_pct"]["zeros"] == 1
    receipt = []
    full = render(data, {**spec, "limit_unbounded": True}, tmp_path / "valid.xlsx", receipt)
    workbook = load_workbook(full)
    assert workbook.sheetnames == ["旧明细表", "旧明细表 (续2)", "旧明细表 (续3)"]
    values = [list(sheet.values) for sheet in workbook]
    assert all(list(sheet[0]) == header for sheet in values)
    assert [len(sheet)-1 for sheet in values] == [240,240,39]
    assert values[0][1] == ("0000", 0, 0, None) and values[2][-1] == ("0518", 5, None, None)
    assert receipt == [{"table":"旧明细表","metric":"m","source":"detail_rows","returned":520,"filtered":519,
                        "written":519,"remaining":0,"upstream":"limited","implicitLimit":False,"pages":3}]
    assert recorded_review({"mock": False, "finding_review": summarize({}, ledger_scopes=receipt)})["ledgerScopes"] == receipt
    assert recorded_review({"mock": False, "finding_review":{"expected":0,"missing":[]}}) is None
    bad = deepcopy(receipt)
    bad[0]["written"] = True
    assert recorded_review({"mock": False, "finding_review": summarize({}, ledger_scopes=bad)}) is None


def test_legal_empty_and_legacy_fallback_are_not_proof_that_column_is_invalid(tmp_path):
    audit = SheetAudit("旧明细表", "m", preview=True)
    data = {"detail_rows": []}
    assert preview_sheet(data, block(), audit)[1] == []
    assert audit.returned == 0 and audit.column_checks == []
    fallback_spec = block(rows="old")
    audit = SheetAudit("旧明细表", "m", preview=True)
    assert preview_sheet({"items":[{"name":"001"}]}, fallback_spec, audit)[1] == [["001", ""]]
    assert not audit.column_error and not audit.can_expand
    assert "沿用既有回退" in audit.notes[0]
    valid = render(data, block(), tmp_path/"empty.xlsx")
    assert list(load_workbook(valid).active.values) == [("编号","所属一级占比")]


def normalize_response(buckets, **extras):
    return Module().normalize(MetricDefinition(id="m", module="multidimensional_breakdown", params=extras), {
        "aggregations": {"m": {"buckets": [{"key": "大类", "doc_count": 3, "m_prov": {"buckets": [
            {"key":"P0", "doc_count":3, "m_month":{"buckets":[{"key":"M1","doc_count":3,"m_slot4":buckets}]}}
        ]}}]}},
    }, {})


def test_module_distinguishes_return_cap_from_per_bucket_es_omissions():
    data = [{"key":"A","doc_count":2},{"key":"B","doc_count":1}]
    above = normalize_response({"buckets":data}, detail_limit=2)
    assert above["detail_total"] == 2 and above["rowset_coverage"] == {}
    cap = normalize_response({"buckets":data}, detail_limit=1)
    assert len(cap["detail_rows"]) == 1 and cap["rowset_coverage"] == {"detail_rows":"limited"}
    es = normalize_response({"buckets":data,"sum_other_doc_count":1}, detail_limit=8)
    assert len(es["detail_rows"]) == 2 and es["rowset_coverage"] == {"detail_rows":"limited","rows":"limited"}


def test_filter_does_not_mistake_sparse_key_for_retired_binding(tmp_path):
    data = {"detail_rows": [{"name": "001", "count": 1, "optional": 2}, {"name": "002", "count": 2}]}
    spec = block([{"key": "name"}, {"key": "optional"}],
                 row_filter={"key": "count", "op": "gt", "value": 1})
    audit = SheetAudit("旧明细表", "m", preview=True)
    assert preview_sheet(data, spec, audit)[1] == [["002", ""]]
    assert audit.column_checks[0]["status"] == "partial" and not audit.column_error
    saved = render(data, spec, tmp_path/"sparse.xlsx")
    assert list(load_workbook(saved).active.values)[1] == ("002", None)
