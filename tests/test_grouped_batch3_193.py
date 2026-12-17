from __future__ import annotations

from terminator.analysis.metrics.standalone import category_anomaly_series, action_plan
from terminator.config.schema import MetricDefinition


def _run(module, params: dict, inputs: dict, data_profile: dict | None = None) -> dict:
    m = module.Module()
    definition = MetricDefinition(id="t_" + m.module, module=m.module, params=params)
    ctx = {
        "query": {"match_all": {}},
        "metric_inputs": inputs,
        "data_profile": data_profile or {},
    }
    return m.normalize(definition, {}, ctx)


def _labels(level: str = "类目") -> dict:
    return {"labels": {"anomaly_board": {"levels": {"total": "合计", "category": level}}}}


def _board() -> dict:
    return {
        "id": "board",
        "series_rows": [
            {"month": "2026-01", "group": "类目:账户问题", "count": 20},
            {"month": "2026-02", "group": "类目:账户问题", "count": 20},
            {"month": "2026-03", "group": "类目:账户问题", "count": 20},
            {"month": "2026-04", "group": "类目:账户问题", "count": 120},
            {"month": "2026-01", "group": "类目:支付问题", "count": 20},
            {"month": "2026-02", "group": "类目:支付问题", "count": 20},
            {"month": "2026-01", "group": "合计", "count": 40},
            {"month": "2026-01", "group": "省份:青岚省", "count": 20},
        ],
        "totals": [
            {"month": "2026-01", "count": 40},
            {"month": "2026-02", "count": 40},
            {"month": "2026-03", "count": 20},
            {"month": "2026-04", "count": 120},
            {"month": "2026-05", "count": 20},
        ],
        "rows": [
            {"level": "类目", "key": "账户问题", "month": "2026-04", "count": 120,
             "kind": "上升", "mom_pct": 500.0},
            {"level": "类目", "key": "账户问题", "month": "2026-05", "count": 20,
             "kind": "下降", "mom_pct": -83.33},
            {"level": "省份", "key": "青岚省", "month": "2026-04", "count": 60,
             "kind": "上升", "mom_pct": 200.0},
        ],
    }


def test_series_only_takes_category_level_groups():
    out = _run(category_anomaly_series, {}, {"board": _board()}, _labels())
    groups = {row["group"] for row in out["series_rows"]}
    assert groups == {"账户问题", "支付问题"}


def test_series_uses_label_level_prefix():
    board = _board()
    board["series_rows"] = [
        {"month": "2026-01", "group": "品类:账户问题", "count": 5},
    ]
    out = _run(category_anomaly_series, {}, {"board": board}, _labels(level="品类"))
    assert out["categories"] == ["账户问题"]
    first = [row for row in out["series_rows"] if row["month"] == "2026-01"]
    assert first == [{"month": "2026-01", "group": "账户问题", "count": 5}]
    assert all(row["count"] == 0 for row in out["series_rows"] if row["month"] != "2026-01")


def test_series_fills_zero_for_missing_months():
    out = _run(category_anomaly_series, {}, {"board": _board()}, _labels())
    account = [row for row in out["series_rows"] if row["group"] == "账户问题"]
    assert [row["month"] for row in account] == ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05"]
    pay = [row for row in out["series_rows"] if row["group"] == "支付问题"]
    assert [row["count"] for row in pay] == [20, 20, 0, 0, 0]


def test_series_anomaly_points_filtered_by_level_and_selection():
    out = _run(category_anomaly_series, {}, {"board": _board()}, _labels())
    points = out["anomaly_points"]
    assert len(points) == 2
    assert {point["group"] for point in points} == {"账户问题"}
    assert points[0]["mom_pct"] == 500.0
    assert points[1]["mom_pct"] == -83.33


def test_series_top_n_cuts_categories():
    out = _run(category_anomaly_series, {"top_n": 1}, {"board": _board()}, _labels())
    assert out["categories"] == ["账户问题"]
    assert {row["group"] for row in out["series_rows"]} == {"账户问题"}


def test_series_without_board_is_empty_not_crash():
    out = _run(category_anomaly_series, {}, {}, _labels())
    assert out["categories"] == [] and out["series_rows"] == [] and out["anomaly_points"] == []


def _plan_rows() -> list[dict]:
    return [
        {"name": "批量处理", "source": "dups",
         "cells": {"coverage": "{sample_size}", "basis": "覆盖{covered_count}单，超时{over24_count}单"}},
        {"name": "缺上游", "source": "nope", "cells": {"coverage": "{total}"}},
    ]


def test_plan_replaces_placeholders_from_source():
    inputs = {"dups": {"sample_size": 1234, "covered_count": 900, "over24_count": 17}}
    out = _run(action_plan, {"rows": _plan_rows()}, inputs)
    assert out["row_count"] == 2
    first = out["rows"][0]
    assert first["name"] == "批量处理" and first["source"] == "dups"
    assert first["coverage"] == "1,234"
    assert first["basis"] == "覆盖900单，超时17单"


def test_plan_missing_upstream_uses_dash():
    out = _run(action_plan, {"rows": _plan_rows()}, {})
    second = out["rows"][1]
    assert second["coverage"] == "—"


def test_plan_missing_field_in_existing_upstream_also_dash():
    out = _run(action_plan, {"rows": _plan_rows()}, {"dups": {}})
    first = out["rows"][0]
    assert first["coverage"] == "—"
    assert first["basis"] == "覆盖—单，超时—单"


def test_plan_float_rounds_to_two_decimals():
    out = _run(action_plan, {"rows": [{"name": "x", "source": "s", "cells": {"v": "{pct}"}}]},
               {"s": {"pct": 33.3333}})
    assert out["rows"][0]["v"] == "33.33"


def test_plan_dotted_path_and_index():
    rows = [{"name": "x", "source": "s", "cells": {"v": "{items.0.name}"}}]
    out = _run(action_plan, {"rows": rows}, {"s": {"items": [{"name": "第一项"}]}})
    assert out["rows"][0]["v"] == "第一项"


def test_plan_no_rows_param_is_empty():
    out = _run(action_plan, {}, {"dups": {"sample_size": 1}})
    assert out["rows"] == [] and out["row_count"] == 0
