"""Bounded optional file counts are separate from validated rows and ES writes."""
import importlib
import json
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from terminator.api.analysis_setup import AnalysisSetup, starter


@pytest.fixture
def review(tmp_path, monkeypatch):
    module = importlib.import_module("terminator.api.app")
    profile = tmp_path / "profiles" / "orders"
    profile.mkdir(parents=True)
    for part, value in starter("orders", "虚构工单", {
        "adapter": "field_pool", "es_index": "fictional_orders",
        "sheet_name": "订单", "required_fields": ["ticket", "status"],
        "field_types": {"ticket": "keyword", "status": "integer"},
    }, None, AnalysisSetup(), {}).items():
        (profile / f"{part}.json").write_text(json.dumps(value))
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(module, "PROFILES_DIR", profile.parent)
    with TestClient(module.create_app()) as client:
        yield client


def _read(client, name, data):
    reply = client.post("/api/profiles/orders/import/headers", files={"file": (name, data)})
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_optional_csv_source_row_count_before_validation(review):
    body = _read(review, "orders.csv", b'ticket,status\n"first\nsecond",bad integer\n\n003,1\n')
    assert body["sourceRows"] == 2  # not physical lines and not accepted records
    assert "rowCount" not in body
    assert "success" not in body and "targetRows" not in body


def test_optional_workbook_count_uses_selected_sheet(review):
    book = Workbook()
    book.active.append(["ticket", "status"])
    book.active.append(["001", 1])
    picked = book.create_sheet("订单")
    picked.append(["ticket", "status"])
    picked.append(["001", 1])
    picked.append(["002", 2])
    picked.append(["003", 3])
    payload = BytesIO()
    book.save(payload)
    assert _read(review, "orders.xlsx", payload.getvalue())["sourceRows"] == 3


def test_over_budget_and_archives_keep_distinct_previews(review):
    oversized_byte_count = b"ticket,status\n" + b"9,1\n" * 530000
    oversized_row_count = b"ticket,status\n" + b"9,1\n" * 20001
    for payload in (oversized_byte_count, oversized_row_count):
        summary = _read(review, "orders.csv", payload)
        assert "sourceRows" not in summary and "rowCount" not in summary
        assert summary["headers"] == ["ticket", "status"]
    payload = BytesIO()
    with ZipFile(payload, "w") as archive:
        archive.writestr("orders.csv", "ticket,status\n001,1\n002,2\n")
    summary = _read(review, "orders.zip", payload.getvalue())
    assert summary["archive"]["rows"] == 2 and "sourceRows" not in summary
