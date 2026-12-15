"""单月没有环比时，跨类别/地区检查也必须在内置的最小标签集下工作。"""

from terminator.analysis.metrics.standalone.multi_level_anomaly import Module
from terminator.config.schema import MetricDefinition


def _run(categories, provinces=(), *, params=None, **config):
    def buckets(items):
        return {"buckets": [{"key": name, "doc_count": n} for name, n in items]}

    board = {
        "levels": {"total": "总体", "province": "地区", "category": "类别", "grid": "网点"},
        "kinds": {"high": "偏高", "low": "偏低"},
        **config,
    }
    data = {
        "key_as_string": "2026-06", "doc_count": sum(n for _, n in categories),
        "test_category": buckets(categories), "test_province": buckets(provinces),
    }
    return Module().normalize(
        MetricDefinition(id="test", module="multi_level_anomaly", params=params or {}),
        {"aggregations": {"test": {"buckets": [data]}}},
        {"target_month": "202606", "data_profile": {"labels": {"anomaly_board": board}}},
    )


def test_concentrated_category_without_optional_labels():
    result = _run([("咖啡", 3)])
    assert result["feedback_count"] == 0
    assert result["anomaly_count"] == 1
    row = result["rows"][0]
    assert (row["key"], row["count"], row["amplitude"], row["kind"]) == ("咖啡", 3, "100.00%", "占比集中")
    assert row["mom_pct"] is None


def test_regional_ratio_does_not_need_a_template_or_feedback():
    result = _run([("咖啡", 6), ("茶", 4)], [("甲", 8), ("乙", 1), ("丙", 1)])
    assert result["feedback_count"] == 0
    assert [(r["kind"], r["amplitude"]) for r in result["rows"]] == [
        ("偏高", "2.40 倍"), ("偏低", "0.30 倍"), ("偏低", "0.30 倍"),
    ]


def test_anomaly_threshold_and_custom_templates_are_respected():
    assert _run([("咖啡", 9), ("茶", 1)])["rows"] == []
    assert _run([])["rows"] == []
    result = _run(
        [("咖啡", 19), ("茶", 1)], [("甲", 16), ("乙", 2), ("丙", 2)],
        amplitude={"category": "占 %.1f%%", "province": "均值 × %.1f"},
        kinds={"high": "高", "low": "低", "structure": "集中"},
    )
    assert [(r["kind"], r["amplitude"]) for r in result["rows"]] == [
        ("高", "均值 × 2.4"), ("低", "均值 × 0.3"), ("低", "均值 × 0.3"), ("集中", "占 95.0%"),
    ]


def test_only_real_feedback_is_counted_when_optional_source_labels_are_absent(tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["城市", "月份", "说明"])
    book.active.append(["甲", "202606", "新店试营业"])
    path = tmp_path / "反馈.xlsx"
    book.save(path)
    book.close()
    result = _run(
        [("咖啡", 10)], [("甲", 8), ("乙", 1), ("丙", 1)],
        params={"feedback_path": str(path)},
        feedback_columns={"province": "城市", "period": "月份", "cause": "说明"},
    )
    assert result["feedback_count"] == 1
    assert result["rows"][0]["cause_source"] == "地区反馈"
    assert result["rows"][0]["cause"] == "新店试营业"
