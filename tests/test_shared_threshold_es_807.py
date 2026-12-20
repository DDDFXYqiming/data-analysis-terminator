from copy import deepcopy
from dataclasses import replace

import pytest

from scripts.seed_shared_thresholds_sample import parts
from terminator.analysis.shared_thresholds import ElasticSource, elastic_source, evaluate, locations, plan
from terminator.business_rule_audit import capture, manifest_usage, note_use
from terminator.business_rules import RuleError
from terminator.config.settings import Settings


def configuration():
    cfg = parts("device")
    data = cfg["data"]
    data.pop("dataset_id")
    data.update(engine="elasticsearch", es_index="test-thresholds", row_filters=[
        {"field": "area", "op": "ne", "value": "hidden"},
    ])
    return cfg


def test_index_identity_and_revision_reuse_only_verified_source(monkeypatch):
    data = configuration()["data"]
    settings = Settings()
    client = object()
    authorized = []
    monkeypatch.setattr("terminator.api.profile_sources.verify_saved_source",
                        lambda data, es: authorized.append((data["es_index"], es)))
    revisions = iter([["physical-id", {"0": 7}, 8], ["physical-id", {"0": 8}, 9], None])
    monkeypatch.setattr("terminator.data.revisions.index_revision", lambda es, index: next(revisions))
    initial = elastic_source(data, client, settings)
    appended = elastic_source(data, client, settings)
    assert initial.identity == appended.identity and initial.revision != appended.revision
    assert authorized == [(data["es_index"], client)] * 2
    with pytest.raises(RuleError, match="无法核实"):
        elastic_source(data, client, settings)
    with pytest.raises(RuleError, match="具体索引"):
        elastic_source({**data, "es_index": "*"}, client, settings)


def test_versions_respect_original_scope_and_label_must_not_act_as_numeric():
    cfg = configuration()
    proof = ElasticSource("es_" + "a" * 32, "b" * 64)
    key = "business_threshold"
    rules = plan(cfg, proof)
    checked = []

    def observe(query, mid):
        assert len(query.spec.dimensions) == 0
        assert [(x.field, x.op, x.values) for x in query.where] == [("area", "ne", ("hidden",))]
        assert next(m for m in query.spec.measures if m.key == "hit").where[-1].value == 24
        checked.append(mid)
        return {"complete": True, "total": 6, "items": [{"hit": 2, "baseline": 2, "valid": 5}]}

    result = evaluate(cfg, rules, rules[key], [], "", observe)
    assert len(set(checked)) == 3 and all(x["hits"] == 2 and x["denom"] == 5 for x in result)
    appended = replace(proof, revision="c" * 64)
    assert plan(cfg, appended)[key].signature == rules[key].signature
    changed = deepcopy(cfg)
    changed["data"]["row_filters"][0]["value"] = "other"
    assert plan(changed, proof)[key].signature != rules[key].signature
    changed["data"].setdefault("field_roles", {})["wait_hours"] = "display"
    with pytest.raises(RuleError, match="预计算标签"):
        plan(changed, proof)


def test_review_lists_explicit_downstream_text_and_rule_usage_carries_short_proof():
    cfg = configuration()
    cfg["metrics"]["metrics"].append({"id": "derived", "inputs": {"facts": "overall"}})
    blocks = cfg["render"]["content_templates"]["sections"]["s"]["blocks"]
    blocks.append({"type": "text", "title": "业务说明", "text": "{{derived::value}}"})
    assert {"kind": "下游/正文引用", "label": "derived → s · 业务说明"} in locations(cfg, {"overall"})["overall"]

    entries = []
    with capture(entries, "docx"):
        note_use({"rule_version": 2, "source_revision": "a" * 16}, kind="shared_threshold", location="total")
        note_use({"rule_version": 2, "source_revision": "not proof"}, kind="shared_threshold", location="other")
    checked = manifest_usage({"mock": False, "business_rule_usage": entries})
    assert checked[0]["sourceRevision"] == "a" * 16
    assert "sourceRevision" not in checked[1]


def test_revoked_connected_index_rejects_before_reading_stats(monkeypatch):
    from fastapi import HTTPException

    data = {**configuration()["data"], "connected_read_only": True}
    settings = Settings(ES_PROFILE_BIND_INDEX="other-authorized-index")
    monkeypatch.setattr("terminator.api.profile_sources.get_settings", lambda: settings)

    def not_allowed(*_):
        raise AssertionError("revoked source must not read index stats")

    monkeypatch.setattr("terminator.data.revisions.index_revision", not_allowed)
    with pytest.raises(HTTPException) as error:
        elastic_source(data, object(), settings)
    assert error.value.status_code == 403 and "不在部署已授权" in error.value.detail
