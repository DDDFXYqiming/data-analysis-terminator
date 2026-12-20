from __future__ import annotations

import importlib
import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from scripts.seed_monthly_analysis_sample import PROFILE, ROOT, install, write_csv
from terminator.config.profile import read_profile
from terminator.data import dataset

module = importlib.import_module("terminator.api.app")


def by_metric(data):
    return {block["metric"]: block["data"] for chapter in data["chapters"]
            for section in chapter["sections"] for block in section["blocks"] if block.get("metric")}


def test_monthly_sample_real_profile_and_next_month(tmp_path: Path, monkeypatch):
    profiles = tmp_path / "profiles"
    profile = profiles / PROFILE
    shutil.copytree(ROOT / "profiles" / PROFILE, profile)
    initial = install(profile)
    assert (initial["version"], initial["rowCount"]) == (1, 13)
    assert install(profile) == initial

    monkeypatch.setattr(module, "PROFILES_DIR", profiles)
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    csv = tmp_path / "march.csv"
    write_csv(csv, next_month=True)
    with TestClient(module.create_app()) as client:
        def refresh(version):
            response = client.get("/api/reports/preview", params={"profile": PROFILE, "refresh": "true"})
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["mock"] is False and data["dataset"]["version"] == version
            values = by_metric(data)
            assert all(not result.get("_error") for result in values.values())
            return values

        base = refresh(1)
        assert base["duplicates"]["engine"] == "duckdb"
        assert base["duplicates"]["values"] == {"whole_extra": 3, "monthly_extra": 2, "excluded_keys": 0}
        assert base["window_difference"]["value"] == 1
        by_window = {(item["period"], item["region"], item["grid"]): item for item in base["duplicate_by_region"]["items"]}
        assert by_window["2026-01", "南区", "G01"]["reducible"] == 0
        assert by_window["2026-01", "北区", "G01"]["reducible"] == by_window["2026-02", "北区", "G01"]["reducible"] == 1
        assert base["coverage_counts"]["values"] == {"all_events": 7, "matched": 6, "entry_hits": 3, "repair_hits": 3}
        assert base["entry_share_all"]["shown"] == "42.86%"
        assert base["entry_share_matched"]["shown"] == "50.00%"
        mapping = {(item["mapping_version"], item["raw_category"], item["category"]) for item in base["mapping_check"]["items"]}
        assert {("v1", "A01", "入口引导"), ("v2", "A01", "设备检修"), ("v1", "X01", "未映射")} == mapping
        delivery = {(item["period"], item["region"]): (item["delivery_state"], item["declared"]) for item in base["delivery"]["items"]}
        assert delivery["2026-01", "新区"] == ("已报", 0)
        assert delivery["2026-02", "南区"] == ("缺报", None)
        assert delivery["2026-02", "新区"] == ("未开办", None)
        coverage = base["reporting_coverage"]
        groups = {(r["key1"], r["key2"]): (r["state"], r["confirmed_count"]) for r in coverage["rows"]}
        assert groups["2026-01", "新区"] == ("zero", 0)
        assert groups["2026-02", "南区"] == ("missing_report", None)
        assert groups["2026-02", "新区"] == ("unopened", None)
        assert coverage["summaryRows"][0]["confirmed_subtotal"] == 7
        assert coverage["summaryRows"][0]["confirmed_total"] is None

        inversion = base["inversions"]
        assert [(item["evidence_key"], item["topic"], item["region"], item["excluded"])
                for item in inversion["inversion_evidence"]] == [("J002", "公共设备状态查询", "北区", True)]
        assert inversion["inversion_totals"]["observed"] == 7
        assert inversion["inversion_totals"]["reversed"] == inversion["inversion_totals"]["undetermined"] == 1
        assert inversion["inversion_totals"]["retained_reversed"] == 0
        assert base["region_delta"]["delta_total"] == -1
        full, filtered = base["anomaly_all"], base["anomaly_filtered"]
        stable = next(r for r in full["rows"] if r["topic"] == "公共设备状态查询" and r["region"] == "北区")
        assert (stable["before"], stable["after"], stable["anomaly_state"]) == (2, 2, "below_threshold")
        [candidate] = filtered["anomalyRows"]
        assert (candidate["region"], candidate["category_code"], candidate["grid"], candidate["topic"]) == (
            "北区", "A01", "G01", "公共设备状态查询",
        )
        assert (candidate["before"], candidate["after"], candidate["growth_pct"], candidate["anomaly_state"]) == (2, 1, -50, "fall")
        assert base["filing_days"]["items"] == [
            {"day": "2026-01-08", "count": 4}, {"day": "2026-02-08", "count": 2}, {"day": "2026-02-16", "count": 1},
        ]

        activity = {(item["period"], item["region"]): (item["observed"], item["without_activity"])
                    for item in base["activity_comparison"]["items"]}
        assert activity["2026-02", "北区"] == (3, 2)
        assert base["governance"]["values"] == {
            "notices": 4, "self_service_matches": 4, "overlap": 2, "notice_extra": 2,
            "self_service_extra": 0, "known_receipts": 0, "actual_reduction": None,
        }
        assert base["coverage_union"]["value"] == 6
        assert base["notice_scenario"]["value"] == 1

        data = read_profile(str(profile))["data"]
        result = dataset.import_local(profile, data, csv, replace=False, expected=1)
        assert (result["dataset"]["version"], result["dataset"]["rowCount"]) == (2, 17)
        current = refresh(2)
        assert current["duplicates"]["values"] == {"whole_extra": 4, "monthly_extra": 2, "excluded_keys": 0}
        assert current["window_difference"]["value"] == 2
        assert current["governance"]["values"]["known_receipts"] == 1
        assert current["governance"]["values"]["actual_reduction"] == 0
        assert current["coverage_counts"]["values"]["all_events"] == 8
        coverage = current["reporting_coverage"]
        march = {r["key2"]: (r["state"], r["confirmed_count"]) for r in coverage["rows"] if r["key1"] == "2026-03"}
        assert march == {"北区": ("recorded", 1), "南区": ("zero", 0), "新区": ("zero", 0)}
        [coverage_summary] = coverage["summaryRows"]
        assert coverage_summary["zero_groups"] == 3
        assert coverage_summary["confirmed_subtotal"] == 8 and coverage_summary["confirmed_total"] is None

        assert current["anomaly_filtered"]["anomalyRows"] == base["anomaly_filtered"]["anomalyRows"]
        assert current["filing_days"]["items"] == [*base["filing_days"]["items"], {"day": "2026-03-08", "count": 1}]

        march = next(r for r in current["inversions"]["inversion_rows"] if r["month"] == "2026-03")
        assert (march["observed"], march["parseable"], march["reversed"], march["retained_parseable"]) == (1, 1, 0, 0)
        assert march["inversion_pct"] == 0 and march["retained_inversion_pct"] is None
        assert install(profile)["version"] == 2
