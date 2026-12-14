from __future__ import annotations

import pytest

from terminator.analysis.metrics.standalone import (
    category_concentration,
    subcategory_regions,
    filtered_share,
)
from terminator.config.schema import MetricDefinition


def _run(module, params: dict, response: dict) -> dict:
    m = module.Module()
    definition = MetricDefinition(id="t_" + m.module, module=m.module, params=params)
    return m.normalize(definition, response, {"query": {"match_all": {}}, "metric_inputs": {}})


def _hits(total: int) -> dict:
    return {"hits": {"total": {"value": total}}}


# ---------- subcategory_regions ----------


def test_l2_province_shape_and_totals():
    response = {
        **_hits(120),
        "aggregations": {
            "t_subcategory_regions": {
                "buckets": [
                    {
                        "key": "售后",
                        "doc_count": 70,
                        "by_province": {"buckets": [
                            {"key": "中城省", "doc_count": 30},
                            {"key": "临港省", "doc_count": 20},
                            {"key": "北湖省", "doc_count": 10},
                            {"key": "西林省", "doc_count": 10},
                        ]},
                    },
                    {
                        "key": "支付",
                        "doc_count": 50,
                        "by_province": {"buckets": [
                            {"key": "青岚省", "doc_count": 50},
                        ]},
                    },
                ]
            }
        },
    }
    out = _run(subcategory_regions, {"top_n": 3}, response)
    assert out["level2_count"] == 2
    assert out["total"] == 120
    first = out["rows"][0]
    assert first["level2"] == "售后" and first["key"] == "售后"
    assert first["province_count"] == 4
    # top_n=3 只列前三个省，不是全列
    assert first["top_provinces"] == "中城省、临港省、北湖省"
    assert [p["province"] for p in first["by_province"]][:2] == ["中城省", "临港省"]


def test_l2_province_empty_is_not_a_crash():
    out = _run(subcategory_regions, {}, {**_hits(0), "aggregations": {}})
    assert out["rows"] == [] and out["level2_count"] == 0 and out["total"] == 0


# ---------- filtered_share ----------


def _share_response(rows: list[tuple[str, int]], total: int, hit: int) -> dict:
    return {
        **_hits(total),
        "aggregations": {
            "t_filtered_share": {"buckets": [{"key": k, "doc_count": c} for k, c in rows]},
            "t_filtered_share_hit": {"doc_count": hit},
        },
    }


def test_pct_share_two_denominators():
    """两个分母必须各算各的：全量与命中量。混用会让「排除后占比」全错。"""
    out = _run(filtered_share, {}, _share_response([("甲", 30), ("乙", 10)], total=100, hit=40))
    assert out["total"] == 100 and out["hit_total"] == 40
    assert out["hit_share_pct"] == 40.0
    assert out["rows"][0] == {"key": "甲", "count": 30, "share_all_pct": 30.0, "share_hit_pct": 75.0}
    assert out["rows"][1]["share_hit_pct"] == 25.0


def test_pct_share_zero_total_does_not_divide_by_zero():
    out = _run(filtered_share, {}, _share_response([("甲", 0)], total=0, hit=0))
    assert out["rows"][0]["share_all_pct"] == 0.0
    assert out["rows"][0]["share_hit_pct"] == 0.0
    assert out["hit_share_pct"] == 0.0


# ---------- category_concentration ----------


def _conc_response(level1: list[tuple[str, int, list[tuple[str, int]]]], all_prov: list[tuple[str, int]]) -> dict:
    return {
        **_hits(sum(c for _, c, _ in level1)),
        "aggregations": {
            "t_category_concentration": {"buckets": [
                {
                    "key": name,
                    "doc_count": count,
                    "t_category_concentration_inner": {"buckets": [{"key": p, "doc_count": c} for p, c in provs]},
                }
                for name, count, provs in level1
            ]},
            "t_category_concentration_all": {"buckets": [{"key": p, "doc_count": c} for p, c in all_prov]},
        },
    }


def test_concentration_cr_and_hhi_by_hand():
    """6 个省各占 1/6 → HHI = 6 × (1/6)² = 0.1667，手工可算。"""
    provs = [(p, 100) for p in ["中城省", "临港省", "北湖省", "西林省", "青岚省", "望海省"]]
    out = _run(
        category_concentration,
        {"cr_size": 3},
        _conc_response([("借阅", 600, provs)], all_prov=provs),
    )
    summary = out["summary"]
    assert summary["top_province"] == "中城省"
    assert summary["top_share_pct"] == 16.67
    assert summary["cr3_share_pct"] == 50.0
    assert summary["hhi"] == 0.1667
    assert summary["province_count"] == 6


def test_concentration_hhi_labels_use_thresholds():
    provs = [("中城省", 900), ("临港省", 100)]
    rules = {"hhi_levels": {"low": 0.1, "mid": 0.25}, "hhi_labels": {"low": "分散", "mid": "中等", "high": "集中"}}
    high = _run(category_concentration, rules, _conc_response([("借阅", 1000, provs)], all_prov=provs))
    assert high["summary"]["hhi"] == 0.82  # 0.9² + 0.1² = 0.82
    assert high["summary"]["hhi_level"] == "集中"

    flat = [(p, 100) for p in ["a", "b", "c", "d", "e", "f", "g", "h"]]
    low = _run(category_concentration, rules, _conc_response([("借阅", 800, flat)], all_prov=flat))
    assert low["summary"]["hhi"] == 0.125
    assert low["summary"]["hhi_level"] == "中等"


def test_concentration_keeps_legacy_detail_key():
    provs = [("中城省", 60), ("临港省", 40)]
    out = _run(category_concentration, {}, _conc_response([("借阅", 100, provs)], all_prov=provs))
    detail = out["detail_rows"][0]
    assert detail["share_pct"] == 60.0
    assert detail["share_in_level1_pct"] == 60.0
    assert detail["share_pct"] == detail["share_in_level1_pct"]


def test_concentration_lq_threshold_filters_by_lift():
    provs = [("中城省", 90), ("临港省", 10)]
    all_prov = [("中城省", 495), ("临港省", 505)]
    # 手写响应而不是用 _conc_response：那个 helper 会把 hits.total 算成 level1 之和，
    # 而 LQ 要的是全体总量，两者必须差得出来才测得到。
    response = {
        **_hits(1000),
        "aggregations": {
            "t_category_concentration": {"buckets": [
                {
                    "key": "借阅",
                    "doc_count": 100,
                    "t_category_concentration_inner": {"buckets": [{"key": p, "doc_count": c} for p, c in provs]},
                }
            ]},
            "t_category_concentration_all": {"buckets": [{"key": p, "doc_count": c} for p, c in all_prov]},
        },
    }
    out = _run(category_concentration, {"lq_threshold": 1.5}, response)
    row = out["rows"][0]
    # 临港省：借阅内 10% / 全体 50.5% → LQ ≈ 0.20
    # 中城省：借阅内 90% / 全体 49.5% → LQ ≈ 1.82，超过 1.5
    assert row["lq_above_provinces"] == "中城省"
    assert row["lq_above_count"] == 1
    assert row["lq_value"] == 1.82
    assert {r["province"]: r["lq"] for r in out["detail_rows"]} == {"中城省": 1.82, "临港省": 0.2}


def test_concentration_detail_limit_truncates_but_reports_total():
    provs = [(f"省{i:02d}", 10) for i in range(30)]
    out = _run(
        category_concentration,
        {"detail_limit": 5},
        _conc_response([("借阅", 300, provs)], all_prov=provs),
    )
    assert len(out["detail_rows"]) == 5
    assert out["detail_total"] == 30  # 截断要报原始条数，否则看不出被截了


@pytest.mark.parametrize("module", [subcategory_regions, filtered_share, category_concentration])
def test_modules_declare_their_name(module):
    assert module.Module.module == module.__name__.rsplit(".", 1)[-1]
    assert hasattr(module.Module, "build_query") and hasattr(module.Module, "normalize")
