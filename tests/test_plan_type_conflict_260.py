from __future__ import annotations

from pathlib import Path

import pytest

from terminator.api.metric_plan import validate_metric_plan


ROOT = Path(__file__).resolve().parents[1]


TYPES = {"loan_date": "date", "branch_name": "keyword", "title": "text", "amount": "float"}
FIELDS = list(TYPES)


def _kinds(report):
    return [f["kind"] for f in report["findings"]]


@pytest.mark.parametrize(
    "module,field",
    [
        ("date_histogram", "loan_date"),
        ("date_histogram_nested", "loan_date"),
        ("date_range", "loan_date"),
        ("terms_distribution", "branch_name"),
        ("classified_distribution", "branch_name"),
    ],
)
def test_correct_pairing_passes(module, field):
    report = validate_metric_plan(
        [{"id": "m", "module": module, field_key(module): field}],
        FIELDS,
        TYPES,
    )
    assert report["ok"], report["findings"]


def field_key(module):
    return "field"


def test_keyword_given_to_date_histogram_is_flagged():
    report = validate_metric_plan(
        [{"id": "m", "module": "date_histogram", "field": "branch_name"}],
        FIELDS,
        TYPES,
    )
    assert not report["ok"]
    assert "type_mismatch" in _kinds(report)
    finding = next(f for f in report["findings"] if f["kind"] == "type_mismatch")
    assert finding["metric"] == "m"
    assert finding["where"] == "field", "必须指到具体参数，否则用户不知道改哪儿"
    assert "branch_name" in finding["hint"]
    assert "keyword" in finding["hint"], "hint 要说清实际类型"


def test_date_given_to_terms_distribution_is_flagged():
    report = validate_metric_plan(
        [{"id": "m", "module": "terms_distribution", "field": "loan_date"}],
        FIELDS,
        TYPES,
    )
    assert not report["ok"]
    finding = next(f for f in report["findings"] if f["kind"] == "type_mismatch")
    assert finding["where"] == "field"
    assert "分类列" in finding["hint"] or "每一天" in finding["hint"]


def test_each_metric_gets_its_own_finding():
    report = validate_metric_plan(
        [
            {"id": "a", "module": "date_histogram", "field": "branch_name"},
            {"id": "b", "module": "terms_distribution", "field": "loan_date"},
        ],
        FIELDS,
        TYPES,
    )
    hits = [f for f in report["findings"] if f["kind"] == "type_mismatch"]
    assert {f["metric"] for f in hits} == {"a", "b"}


def test_without_field_types_nothing_is_flagged():
    report = validate_metric_plan(
        [{"id": "m", "module": "date_histogram", "field": "branch_name"}],
        FIELDS,
    )
    assert report["ok"], report["findings"]


def test_field_missing_type_entry_is_not_flagged():
    report = validate_metric_plan(
        [{"id": "m", "module": "date_histogram", "field": "unknown_type_col"}],
        ["unknown_type_col"],
        TYPES,
    )
    assert report["ok"], report["findings"]


def test_unknown_field_reports_only_unknown_not_type():
    report = validate_metric_plan(
        [{"id": "m", "module": "date_histogram", "field": "no_such_field"}],
        FIELDS,
        TYPES,
    )
    kinds = _kinds(report)
    assert "unknown_field" in kinds
    assert "type_mismatch" not in kinds


def test_no_module_rule_means_no_type_check():
    report = validate_metric_plan(
        [{"id": "m", "module": "sum_by_field", "field": "branch_name"}],
        FIELDS,
        TYPES,
    )
    assert "type_mismatch" not in _kinds(report)


def test_rules_come_from_modules_not_a_copy():
    src = (ROOT / "src" / "terminator" / "api" / "metric_plan.py").read_text(encoding="utf-8")
    assert "_FIELD_TYPE_RULES" in src
    assert "from terminator.api.modules import _FIELD_TYPE_RULES" in src


def test_endpoint_rejects_bad_field_types_shape():
    src = (ROOT / "src" / "terminator" / "api" / "app.py").read_text(encoding="utf-8")
    assert 'fieldTypes 必须是对象或省略' in src


def test_endpoint_forwards_field_types():
    src = (ROOT / "src" / "terminator" / "api" / "app.py").read_text(encoding="utf-8")
    assert "validate_metric_plan(metrics, fields, field_types)" in src


def test_sidecar_schema_exposes_field_types():
    src = (ROOT / "tools" / "pi-sidecar" / "plan-tools.mjs").read_text(encoding="utf-8")
    assert "fieldTypes:" in src
    assert "fieldTypes: params.fieldTypes" in src
