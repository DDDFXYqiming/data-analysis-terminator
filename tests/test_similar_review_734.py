import importlib
import json
import shutil
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from scripts.seed_similar_review_sample import A, B, PROFILE, ROOT, install
from terminator.analysis.metrics._llm_usage import metric_uses_llm
from terminator.analysis.metrics.result_contract import describe
from terminator.analysis.metrics.standalone.duplicate_exact import ExactPolicy
from terminator.analysis.metrics.standalone.duplicate_groups import _cluster_candidates
from terminator.analysis.metrics.standalone.similar_review import Review, Rules
from terminator.api.profiles_io import write_profile
from terminator.api.schema_samples import from_schema
from terminator.config.profile import read_profile

APP = importlib.import_module("terminator.api.app")


@pytest.fixture
def project(monkeypatch, tmp_path):
    profile = tmp_path / "profiles" / PROFILE
    shutil.copytree(ROOT / "profiles" / PROFILE, profile)
    monkeypatch.setattr(APP, "PROFILES_DIR", profile.parent)
    monkeypatch.setattr(APP, "REPO_ROOT", tmp_path)
    return profile


def trial(client, project, definition):
    preview = client.post("/api/metrics/preview", json={"profile": project.name, "metric": definition})
    assert preview.is_success and preview.json()["mock"] is False, preview.text
    return preview.json()["data"]


def test_real_duckdb_preserves_exact_and_evidence_is_redacted(project):
    install(project)
    cfg = read_profile(str(project))
    definition, = cfg["metrics"]["metrics"]
    assert "similar_audit" not in from_schema(cfg, [definition])
    assert not metric_uses_llm({**definition, "reason_prompt": "不发送", "meaning_prompt": "也不发送"})
    assert metric_uses_llm({**definition, "duplicate_similar_evidence": False, "reason_prompt": "旧配置"})

    with TestClient(APP.create_app()) as client:
        result = trial(client, project, definition)
        review = result["similar_review"]
        assert review["status"] == "ok"
        assert (review["observed"], review["compared"], review["exact_copies"], review["missing_key"]) == (11, 9, 1, 1)
        assert (review["candidate_groups"], review["candidate_pairs"], result["exact_reducible"]) == (2, 2, 1)
        assert result["similar_reducible"] is None
        assert [(r["source_version"], r["anchor_row"], r["candidate_row"], r["month"])
                for r in result["similar_evidence_rows"]] == [(1, 1, 4, "2026-01"), (1, 6, 7, "2026-02")]
        assert {r["province"] for r in result["similar_evidence_rows"]} == {"北"}
        assert all(token not in str(result) for token in (A, B, "private-id-"))
        raw_object = trial(client, project, {**definition, "object_field":"content"})
        assert A not in str(raw_object) and not raw_object["semantic_group_count"]
        assert set(describe("duplicate_groups", definition)["rowSets"]["similar_evidence_rows"]) == set(result["similar_evidence_rows"][0])

        legacy = trial(client, project, {**definition, "duplicate_similar_evidence": False})
        assert legacy["exact_totals"] == result["exact_totals"] and "similar_review" not in legacy
        assert legacy["exact_rows"][0]["sample"] == A

        limited = trial(client, project, {**definition, "top_size": 1})
        assert limited["similar_review"]["candidate_pairs"] == 2 and limited["similar_review"]["display_omitted"] == 1
        exact_same = trial(client, project, {**definition, "similar_bucket": 2, "similarity_threshold": 1})
        assert exact_same["similar_review"]["status"] == "partial"
        assert exact_same["similar_review"]["candidate_groups"] == 0 and exact_same["similar_group_count"] is None
        assert exact_same["similar_review"]["comparison_omitted"] == 1

        req = {"id": "similar_audit", "module": "duplicate_groups", "expected_metric": json.dumps(definition)}
        bad = client.post(f"/api/profiles/{project.name}/metrics", json={**req, "params": {"theme_field": "content"}})
        assert bad.status_code == 400
        bad = client.post(f"/api/profiles/{project.name}/metrics", json={**req, "params": {"scope": "all"}})
        assert bad.status_code == 400
        saved = client.post(f"/api/profiles/{project.name}/metrics", json={**req, "params": {"similarity_threshold": .99}})
        assert saved.status_code == 201, saved.text
        latest, = read_profile(str(project))["metrics"]["metrics"]
        zero = trial(client, project, latest)
        assert zero["similar_review"]["status"] == "ok" and zero["similar_group_count"] == 0
        assert zero["exact_reducible"] == 1


def test_real_authorized_month_uses_source_not_scoped_sequence_positions(project):
    install(project)
    cfg = read_profile(str(project))
    definition, = cfg["metrics"]["metrics"]
    cfg["data"].update(target_month="2026-02", row_filters=[{"field": "region", "op": "eq", "value": "北"}])
    write_profile(project, {"data": cfg["data"]})
    with TestClient(APP.create_app()) as client:
        data = trial(client, project, definition)
        assert data["similar_review"]["observed"] == 3 and data["exact_reducible"] == 0
        hit, = data["similar_evidence_rows"]
        assert (hit["source_version"], hit["anchor_row"], hit["candidate_row"]) == (1, 6, 7)


def test_unsupported_source_overlong_input_and_verified_row_position():
    cfg = read_profile(str(ROOT / "profiles" / PROFILE))
    definition, = cfg["metrics"]["metrics"]
    policy = ExactPolicy.parse(definition)
    with pytest.raises(ValueError, match="只支持"):
        Rules.parse(definition, policy, {**cfg["data"], "engine": "elasticsearch", "dataset_id": None})
    rules = Rules.parse(definition, policy, cfg["data"])
    snapshot = SimpleNamespace(version=8, schema=cfg["data"]["field_types"])
    review = Review(rules, snapshot, policy.min_chars)
    row = {"region": "北", "grid": "G01", "theme": "设备", "period": "2026-02", "content": "x" * 513}
    with pytest.raises(ValueError, match="来源行号"):
        Review(rules, snapshot, policy.min_chars).add({}, row)
    review.add({"_source_row": 22}, row)
    export = review.finish(_cluster_candidates)["similar_review"]
    assert export["long_content"] == 1 and export["status"] == "partial" and export["candidate_groups"] == 0
