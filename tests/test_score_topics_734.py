import importlib
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from scripts.seed_low_score_sample import PROFILE, ROOT, install
from terminator.analysis.metrics.result_contract import describe
from terminator.api.profiles_io import write_profile
from terminator.api.schema_samples import from_schema
from terminator.config.profile import read_profile
from terminator.data import dataset

APP = importlib.import_module("terminator.api.app")


@pytest.fixture
def project(monkeypatch, tmp_path):
    profiles = tmp_path / "profiles"
    name = profiles / PROFILE
    shutil.copytree(ROOT / "profiles" / PROFILE, name)
    monkeypatch.setattr(APP, "PROFILES_DIR", profiles)
    monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
    return name


def score(cfg):
    return next(m for m in cfg["metrics"]["metrics"] if m["id"] == "low_score")


def trial(client, name, definition):
    preview = client.post("/api/metrics/preview", json={"profile": name, "metric":definition})
    assert preview.is_success and preview.json()["mock"] is False,preview.text
    return preview.json()["data"]


def test_real_score_scope_ratio_true_zero_and_opaque_evidence(project):
    install(project)
    cfg = read_profile(str(project))
    definition = score(cfg)
    assert "low_score" not in from_schema(cfg, [definition])
    with TestClient(APP.create_app()) as client:
        raw = trial(client,project.name,definition)
        assert (raw["total"],raw["valid"],raw["low"],raw["low_pct"]) == (13,6,3,50)
        assert (raw["blank"],raw["format_error"],raw["out_of_range"],raw["unknown"]) == (3,2,2,0)
        groups = {row["topic"]: row for row in raw["scoreGroups"]}
        assert (groups["服务"]["valid"],groups["服务"]["low"],groups["服务"]["low_pct"]) == (3,2,pytest.approx(66.666666))
        assert groups["设施"]["low_pct"] == 0 and groups["交接"]["low_pct"] is None
        assert groups[None]["low"] == 1 and sum(r["total"] for r in groups.values()) == raw["total"]
        assert [r["sourceRow"] for r in raw["scoreEvidence"]] == [1,2,13]
        assert all(set(r) == {"sourceRow","topic","state","reason"} for r in raw["scoreEvidence"]+raw["scoreExceptionRows"])
        assert "score-01" not in str(raw) and "不可解析" not in str(raw)
        limited = trial(client,project.name,{**definition,"quality_score_limit":1})
        assert limited["low"]==3 and set(limited["truncatedRowSets"])=={"scoreGroups","scoreEvidence","scoreExceptionRows"}
        assert len(limited["scoreEvidence"]) == 1
        assert set(describe("column_quality",definition)["rowSets"]["scoreSummary"]) == set(raw["scoreSummary"][0])
        legacy = next(m for m in cfg["metrics"]["metrics"] if m["id"]=="original_score_check")
        assert trial(client,project.name,legacy)["rows"][0]["valid"] == 6

        req = {"id":"low_score","module":"column_quality","expected_metric":json.dumps(definition)}
        bad = client.post(f"/api/profiles/{project.name}/metrics",json={**req,"params":{"quality_score_cutoff":6}})
        assert bad.status_code==400
        saved = client.post(f"/api/profiles/{project.name}/metrics",json={**req,"params":{"quality_score_cutoff":2}})
        assert saved.status_code==201,saved.text
        latest = score(read_profile(str(project)))
        assert trial(client,project.name,latest)["scoreEvidence"] == [
            {"topic":"服务","sourceRow":1,"state":"low","reason":"低于设定阈值"}
        ]
        new_data = {**cfg["data"], "target_month":"2026-02",
                    "row_filters":[{"field":"region","op":"eq","value":"南"}]}
        write_profile(project,{"data":new_data})
        changed = trial(client,project.name,latest)
        assert (changed["total"],changed["valid"],changed["low"],changed["low_pct"]) == (4,2,0,0)
        assert changed["blank"] == 1 and changed["out_of_range"] == 1


def test_typed_null_remains_uncertain_not_a_proven_blank(project):
    config = read_profile(str(project))
    metric = score(config)
    with TestClient(APP.create_app()) as client:
        missing = client.post("/api/metrics/preview",json={"profile":project.name,"metric":metric})
        assert missing.status_code == 400 and "还没有有效版本" in missing.text and "low_pct" not in missing.text
        data = {**config["data"],"field_types":{**config["data"]["field_types"],"score_raw":"number"}}
        write_profile(project,{"data":data})
        rows = [
            {"record_id":"one","period":"2026-01","day":"2026-01-12","region":"虚构","theme":"探访","score_raw":None},
            {"record_id":"two","period":"2026-01","day":"2026-01-12","region":"虚构","theme":"探访","score_raw":0},
        ]
        dataset.publish_rows(project,data,data["field_types"],lambda:(2,iter(rows)),replace=True)
        value = trial(client,project.name,metric)
        assert (value["valid"],value["low"],value["blank"],value["unknown"]) == (1,1,0,1)
        assert value["scoreExceptionRows"][0]["state"] == "unknown"
