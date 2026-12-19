from __future__ import annotations

from collections import Counter
import importlib
import shutil

from fastapi.testclient import TestClient

from scripts.seed_other_class_sample import PROFILE, ROOT, install, write_csv
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile
from terminator.data import dataset

APP = importlib.import_module("terminator.api.app")


def test_other_class_exact_totals_residual_and_append(tmp_path, monkeypatch):
    profile = tmp_path / "profiles" / PROFILE
    shutil.copytree(ROOT / "profiles" / PROFILE, profile)
    monkeypatch.setattr(APP, "PROFILES_DIR", profile.parent)
    monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
    v1 = install(profile)
    assert (v1["version"], v1["rowCount"]) == (1, 10)
    cfg = read_profile(str(profile))
    metrics = {m["id"]: m for m in cfg["metrics"]["metrics"]}
    assert (metrics["other_totals"]["filters"] == metrics["other_split"]["filters"]
            == metrics["other_top"]["filters"])
    assert "limit" not in metrics["other_split"]
    file = tmp_path / "next.csv"
    write_csv(file, next_month=True)

    with TestClient(APP.create_app()) as client:
        def results(version):
            response = client.get("/api/reports/preview", params={"profile": PROFILE, "refresh": "true"})
            assert response.status_code == 200, response.text
            summary = response.json()
            assert summary["mock"] is False and summary["dataset"]["version"] == version
            data = {b["metric"]: b["data"] for chapter in summary["chapters"]
                    for s in chapter["sections"] for b in s["blocks"] if b.get("metric")}
            assert all(not metric.get("_error") for metric in data.values())
            return data

        def check(data, expected, categorized, coverage):
            parent, child, top = (data[key] for key in ("other_totals", "other_split", "other_top"))
            assert parent["values"] == expected and parent["total"] == expected["original"]
            assert child["complete"] and child["fullMeasureTotals"]["count"] == expected["original"]
            assert child["total"] == expected["original"]
            assert child["groupCoverage"] == {"all": coverage, "listed": coverage, "omitted": 0}
            counts, states = Counter(), Counter()
            for row in child["items"]:
                counts[row["child"]] += row["count"]
                states[row["state"]] += row["count"]
            assert counts == categorized
            assert states == {"已归子类": expected["assigned"], "子类码未填": expected["missing"],
                              "子类码未映射": expected["unmapped"]}
            assert data["other_balance"]["value"] == 0
            assert top["complete"] is False and top["groupCoverage"] == {"all": 3, "listed": 1, "omitted": 2}
            assert top["items"][0]["count"] < top["fullMeasureTotals"]["count"] == expected["original"]

        initial = results(1)
        check(initial, {"original": 6, "assigned": 4, "unassigned": 2, "missing": 1, "unmapped": 1},
              {"导航协助": 2, "设施协助": 2, "未分配": 2}, 5)
        snapshot = dataset.import_local(profile, cfg["data"], file, replace=False, expected=1)["dataset"]
        assert (snapshot["version"], snapshot["rowCount"]) == (2, 14)
        latest = results(2)
        check(latest, {"original": 9, "assigned": 6, "unassigned": 3, "missing": 1, "unmapped": 2},
              {"导航协助": 3, "设施协助": 3, "未分配": 3}, 8)
        assert install(profile)["version"] == 2
        assert [r for r in latest["other_split"]["items"] if r["period"] != "2026-03"] == initial["other_split"]["items"]

        limited = {**metrics["other_split"], "limit": 1}
        response = client.post("/api/metrics/preview", json={"profile": PROFILE, "metric": limited})
        assert response.is_success and response.json()["mock"] is False, response.text
        data = response.json()["data"]
        assert not data["complete"] and data["groupCoverage"] == {"all": 8, "listed": 1, "omitted": 7}
        assert data["items"][0]["count"] == 2 and data["fullMeasureTotals"]["count"] == 9

        cfg["data"].update(target_month="2026-03", row_filters=[{"field": "region", "op": "eq", "value": "南"}])
        write_profile(profile, {"data": cfg["data"]})
        selected = results(2)
        assert selected["other_totals"]["values"] == {"original": 2, "assigned": 1, "unassigned": 1,
                                                      "missing": 0, "unmapped": 1}
        assert selected["other_split"]["fullMeasureTotals"]["count"] == 2
        assert selected["other_balance"]["value"] == 0
