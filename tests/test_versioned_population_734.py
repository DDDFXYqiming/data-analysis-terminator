from __future__ import annotations

import importlib
import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from scripts.seed_monthly_analysis_sample import PROFILE, ROOT, install
from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.linked_population import _count_value, _query, configuration
from terminator.config.profile import read_profile
from terminator.data.link_sources import auxiliary_at_version

APP = importlib.import_module("terminator.api.app")

V1 = (
    "账期,地区,人员,标准名称\n"
    "2026-01,北区,10,北区一版\n2026-01,南区,,待核\n2026-02,北区,0,北区零人\n"
    "2026-01,隔离样例,12,不得出现在报表\n"
)
V2 = "账期,地区,人员,标准名称\n2026-01,北区,20,北区二版\n2026-02,北区,3.5,人数非法\n"
V3 = "账期,地区,人员,标准名称\n2026-01,北区,20,重复一\n2026-01,北区,25,重复二\n2026-02,北区,0,北区零人\n"


def report_metrics(data):
    return {block["metric"]: block["data"] for chapter in data["chapters"]
            for section in chapter["sections"] for block in section["blocks"] if block.get("metric")}


def test_versioned_people_join_and_invalidation_through_real_api(tmp_path: Path, monkeypatch):
    root = tmp_path / "profiles"
    profile = root / PROFILE
    shutil.copytree(ROOT / "profiles" / PROFILE, profile)
    install(profile)
    monkeypatch.setattr(APP, "PROFILES_DIR", root)
    monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)

    def preview(client, *, refresh=True, **params):
        res = client.get("/api/reports/preview", params={"profile": PROFILE, "refresh": refresh, **params})
        assert res.is_success and res.json()["mock"] is False, res.text
        return res.json()

    with TestClient(APP.create_app()) as client:
        absent = report_metrics(preview(client))
        assert absent["personnel_current"]["status"] == "missing_source"
        assert absent["personnel_pinned"]["status"] == "version_unavailable"
        route = f"/api/profiles/{PROFILE}/linked-sources/auxiliary"

        def upload(text, expected):
            return client.post(route, data={"expected_version": expected},
                               files={"file": ("people.csv", text.encode(), "text/csv")})

        receipt = upload(V1, 0)
        assert receipt.is_success and receipt.json()["auxiliary"]["version"] == 1, receipt.text
        data = report_metrics(preview(client))
        current = data["personnel_current"]
        rates = {(r["key1"], r["key2"]): r for r in current["rateRows"]}
        assert len(rates) == 3 and current["mainRows"] == 7 and current["auxVersion"] == 1
        north = rates["2026-01", "北区"]
        assert (north["numerator"], north["denominator"], north["rate"]) == (3, 10, 30)
        south = rates["2026-01", "南区"]
        assert south["denominator"] is None and south["rate"] is None and south["state"] == "empty"
        zero = rates["2026-02", "北区"]
        assert zero["denominator"] == 0 and zero["rate"] is None and zero["state"] == "zero"
        assert current["rateRows"] == data["personnel_pinned"]["rateRows"]

        stale = upload(V2, 0)
        assert stale.status_code == 409
        receipt = upload(V2, 1)
        assert receipt.is_success and receipt.json()["auxiliary"]["version"] == 2, receipt.text
        refreshed = report_metrics(preview(client, refresh=False))
        current, pin = (refreshed[k] for k in ("personnel_current", "personnel_pinned"))
        assert (current["auxVersion"], pin["auxVersion"]) == (2, 1)
        assert current["mainVersion"] == pin["mainVersion"] == 1
        now, before = current["rateRows"][0], pin["rateRows"][0]
        assert (now["rate"], now["auxiliaryLabel"], before["rate"], before["auxiliaryLabel"]) == (
            15, "北区二版", 30, "北区一版",
        )
        assert [r["state"] for r in current["rateRows"][1:]] == ["unmatched", "invalid"]
        shape = describe("lookup_reconcile", {"lookup_population_field": "人员", "lookup_left_keys": ["period", "region"]})
        assert all(set(row) == set(shape["rowSets"]["rateRows"]) for row in current["rateRows"])
        assert set(current["summaryRows"][0]) == set(shape["rowSets"]["summaryRows"])

        receipt = upload(V3, 2)
        assert receipt.json()["auxiliary"]["version"] == 3
        active = report_metrics(preview(client))
        assert active["personnel_current"]["rateRows"][0]["state"] == "ambiguous"
        assert active["personnel_current"]["rateRows"][0]["rate"] is None
        assert active["personnel_pinned"]["rateRows"][0]["rate"] == 30
        kept = preview(client, refresh=False, structure=True, reuse=True)
        assert kept["previewReused"] is True
        pinned = auxiliary_at_version(profile, read_profile(str(profile))["data"], 1)
        pinned.path.rename(pinned.path.with_suffix(".unavailable"))  # Simulate a missing retained snapshot.
        withheld = preview(client, refresh=False, structure=True, reuse=True)
        assert withheld["previewReused"] is False
        unavailable = report_metrics(preview(client, refresh=False))
        assert unavailable["personnel_pinned"]["status"] == "version_unavailable"
        assert unavailable["personnel_pinned"]["auxVersion"] is None
        assert unavailable["personnel_current"]["auxVersion"] == 3


def test_population_never_borrows_an_unauthorized_group_denominator():
    setup = configuration({"lookup_left_keys": ["period", "region"], "lookup_right_keys": ["month", "area"],
                           "lookup_population_field": "headcount"})
    context = {"data_profile": {"field_types": {"period": "keyword", "region": "keyword", "team": "keyword"},
                                "row_filters": [{"field": "team", "op": "eq", "value": "only-this-team"}]}}
    with pytest.raises(ValueError, match="未纳入联合键的授权筛选"):
        _query(setup, context)
    assert _count_value("003") == ("ok", 3)
    assert _count_value("-1") == ("invalid", None)
    assert _count_value("0") == ("zero", 0)
