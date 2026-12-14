from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from terminator.analysis.metrics import metric_module
from terminator.analysis.metrics._llm_usage import metric_uses_llm
from terminator.config.schema import MetricDefinition
from terminator.data.derived_fields import DerivedFields


def _data():
    return {
        "adapter": "field_pool",
        "required_fields": ["id", "shelf", "kind", "start", "end"],
        "field_types": {"id": "keyword", "shelf": "keyword", "kind": "keyword", "start": "datetime", "end": "datetime"},
        "identity_fields": ["id"],
        "derived_fields": {
            "period": {"op": "date", "source": "start", "format": "%Y-%m"},
            "duration": {"op": "elapsed_hours", "source": "start", "end": "end"},
            "delayed": {"op": "threshold", "source": "duration", "limit": 2},
            "slot": {"op": "hour_range", "source": "start", "ranges": [{"start": 7, "end": 10, "label": "早"}]},
            "weekday": {"op": "weekday", "source": "start", "labels": list("一二三四五六日")},
            "quarter": {"op": "quarter", "source": "start"},
            "topic": {"op": "lookup", "source": "shelf", "values": {"A": "文学", "B": "艺术"}, "default": "其他"},
        },
    }


def test_derived_fields_follow_declaration_order():
    fields = DerivedFields(_data())
    row = {"start": "20250303070000", "end": "2025-03-03T09:00:00", "shelf": "A"}
    result = fields.apply(row)
    assert result == dict(
        row, duration=2.0, delayed=0, slot="早", weekday="一", quarter="Q1", period="2025-03", topic="文学"
    )
    assert "quarter" not in row
    assert fields.apply(dict(row, end="20250303100000"))["delayed"] == 1
    assert fields.apply(dict(row, start="20250303100000"))["slot"] is None
    assert fields.apply(dict(row, start=""))["duration"] is None
    assert fields.apply(dict(row, shelf="X"))["topic"] == "其他"


@pytest.mark.parametrize("rule", [
    {"op": "weekday", "source": "start", "labels": ["一"]},
    {"op": "threshold", "source": "delay", "limit": "two"},
    {"op": "hour_range", "source": "start", "ranges": [{"start": 9, "end": 8, "label": "空"}]},
    {"op": "elapsed_hours", "source": "start"},
    {"op": "unknown", "source": "start"},
])
def test_invalid_rules_fail_before_import(rule):
    with pytest.raises(ValueError, match="example"):
        DerivedFields({"derived_fields": {"example": rule}})


def test_forward_dependency_is_rejected():
    cfg = _data()
    cfg["derived_fields"] = dict(reversed(cfg["derived_fields"].items()))
    with pytest.raises(ValueError, match="duration"):
        DerivedFields(cfg)


def test_region_anomaly_includes_non_geographic_labels():
    mod = metric_module("anomaly_province")
    params = {
        "province_field": "shelf", "category_field": "kind", "target_value": "出借",
        "reference_value": "归还", "anomaly_z": 1, "allowed_regions": ["A", "B", "C"],
    }
    definition = MetricDefinition(id="r", module=mod.module, params=params)
    query = mod.build_query(definition, {"query": {"term": {"period": "2025-03"}}})
    assert query["query"] == {"term": {"period": "2025-03"}}
    assert query["aggs"]["r"]["terms"]["include"] == ["A", "B", "C"]
    assert query["aggs"]["r"]["aggs"]["target"]["filter"] == {"term": {"kind": "出借"}}
    buckets = [
        {"key": key, "doc_count": 10, "target": {"doc_count": count}, "reference": {"doc_count": 10-count}}
        for key, count in zip("ABC", (1, 1, 10))
    ]
    result = mod.normalize(definition, {"aggregations": {"r": {"buckets": buckets}}}, {})
    assert result["province_count"] == 3
    assert result["anomalies"][0]["province"] == "C"
    assert result["avg_rate"] == 40
    assert not metric_uses_llm({"module": mod.module, **params})
    assert metric_uses_llm({"module": mod.module, "llm_enabled": True})


def test_real_index_scope_and_derived_fields(tmp_path: Path):
    from elasticsearch import Elasticsearch
    from openpyxl import Workbook

    from terminator.analysis.metrics.execution import execute_metrics
    from terminator.data.importer import import_excel_to_es

    url = os.environ.get("TEST_ES_URL")
    if not url:
        pytest.skip("请指定独立测试集群 TEST_ES_URL")
    es = Elasticsearch(url)
    idx = "pytest_dat_" + uuid.uuid4().hex
    data = _data()
    file = tmp_path / "books.xlsx"
    wb = Workbook()
    sheet = wb.active
    sheet.append(data["required_fields"])
    for i, (shelf, kind) in enumerate([("A", "出借"), ("B", "出借"), ("C", "归还"), ("D", "归还")], 1):
        sheet.append([str(i), shelf, kind, f"2025-03-0{i} 07:00:00", f"2025-03-0{i} 10:00:00"])
    wb.save(file)
    wb.close()
    params = {
        "province_field": "shelf", "category_field": "kind", "target_value": "出借", "reference_value": "归还",
        "label_field": "topic", "time_field": "start", "source_field": "quarter", "llm_enabled": True,
    }
    cfg = [{"id": "r", "module": "anomaly_province", **params},
           {"id": "s", "module": "summary_overall_analysis", **params,
            "overall_template": "{total}/{target}/{reference}", "hotspot_fixed_template": "{mid_count}"},
           {"id": "hours", "module": "terms_distribution", "field": "delayed"}]
    context = {"es": es, "es_index": idx, "query": {"range": {"start": {"lt": "2025-03-04"}}}}
    try:
        for _ in range(2):
            result = import_excel_to_es(es, idx, file, profile=data)
            assert result["success"] == 4 and not result["failed"]
        assert es.count(index=idx)["count"] == 4
        results = execute_metrics(es, ("r", "s", "hours"), cfg, context, skip_llm=True)
        assert results["r"]["province_count"] == 3
        assert results["s"]["overall_text"] == "3/2/1"
        assert results["s"]["hotspot_text"] == "1"
        assert results["hours"]["items"][0] == {"key": 1, "count": 3, "share_pct": 100.0}
    finally:
        if es.indices.exists(index=idx):
            es.indices.delete(index=idx)
        es.close()
