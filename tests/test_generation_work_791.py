import json
import logging

from terminator.agent_core import TerminatorAgent
from terminator.analysis.metrics.execution import inspect_metric_work, reusable_result
from terminator.api.profiles_io import write_profile
from terminator.config.profile import read_profile
from terminator.data import dataset


def profile(target):
    target.mkdir(parents=True)
    fields = {"region": "keyword", "score": "integer"}
    data = {"engine": "duckdb", "dataset_id": dataset.new_id(), "field_types": fields}
    metrics = [
        {"id": "baseline", "module": "aggregate", "measures": [{"key": "n", "op": "count"}]},
        {"id": "by_region", "module": "aggregate", "dimensions": [{"key": "region", "field": "region"}],
         "measures": [{"key": "n", "op": "count"}]},
        {"id": "view", "module": "result_projection", "inputs": {"source": "by_region"},
         "row_set": "items", "key_column": "region", "value_column": "n"},
    ]
    report = {"title": "批建生成预告", "chapters": [{"id": "chapter", "number": 1, "title": "生成",
              "sections": [{"id": "s", "title": "分区", "renderer": "table_section", "metrics": ["baseline","view"]}]}]}
    render = {"content_templates": {"sections": {"s": {"blocks": [{"type": "text", "text": "原正文"}]}}}}
    write_profile(target, {"data": data, "report": report, "metrics": {"metrics": metrics}, "render": render})
    records = [{"region": "甲", "score": 4}, {"region": "甲", "score": 1}, {"region": "乙", "score": 5}]
    dataset.publish_rows(target, data, fields, lambda: (len(records), iter(records)), replace=True)
    return data, fields, records, metrics, render


def test_generation_plan_matches_formal_partial_hits_and_real_dataset_changes(tmp_path, caplog):
    target = tmp_path / "profiles" / "work"
    data, fields, records, metrics, render = profile(target)

    def work():
        rows = TerminatorAgent().inspect_generation(read_profile(str(target)))
        return {item["metric"]: item["work"] for item in rows}

    def go():
        caplog.clear()
        with caplog.at_level(logging.INFO):
            report = TerminatorAgent().analyze(profile_path=str(target), checkpoint_for_render=True)
        actual = {r.message.split("metric=", 1)[-1].split(" ", 1)[0]
                  for r in caplog.records if r.message.startswith("analysis metric=")}
        return report.metric_results, actual

    initial = {"baseline": "query", "by_region": "query", "view": "derive"}
    assert work() == initial
    stats, searched = go()
    assert searched == {"baseline", "by_region"} and {row["key"]: row["value"] for row in stats["view"]["rows"]} == {"甲": 2, "乙": 1}
    render["content_templates"]["sections"]["s"]["blocks"][0]["text"] = "仅正文调整"
    write_profile(target, {"render": render})
    assert work() == dict.fromkeys(initial, "reuse")
    assert go()[1] == set()

    metrics[1]["filters"] = [{"field": "score", "op": "gt", "value": 2}]
    write_profile(target, {"metrics": {"metrics": metrics}})
    assert work() == {"baseline": "reuse", "by_region": "query", "view": "derive"}
    stats, searched = go()
    assert searched == {"by_region"} and {row["key"]: row["value"] for row in stats["view"]["rows"]} == {"甲": 1, "乙": 1}

    records.append({"region": "甲", "score": 8})
    dataset.publish_rows(target, data, fields, lambda: (len(records), iter(records)), replace=True)
    assert work() == initial
    stats, searched = go()
    assert searched == {"baseline", "by_region"}
    assert stats["baseline"]["values"]["n"] == 4 and {row["key"]: row["value"] for row in stats["view"]["rows"]}["甲"] == 2

    # Same metrics with changed visibility may not use the previous broader result.
    data["row_filters"] = [{"field": "region", "op": "eq", "value": "乙"}]
    write_profile(target, {"data": data})
    assert work() == initial
    assert go()[0]["baseline"]["values"]["n"] == 1

    # A changed local aggregate must not recover a mismatched or corrupted slot
    # from the proof index itself. The index contains no metric results.
    from terminator.analysis.result_store import ResultStore
    from terminator.config.profile import metric_requirements_from_profile

    cfg = read_profile(str(target))
    store = ResultStore(target, cfg, metric_requirements_from_profile(cfg), TerminatorAgent().settings)
    proof = json.loads(store.formal_index.read_bytes())
    assert set(proof) == {"content", "metrics"} and set(proof["metrics"]) == set(initial)
    store.path.write_bytes(store.path.read_bytes()[:-1])
    metrics[1]["filters"][0]["value"] = 3
    write_profile(target, {"metrics": {"metrics": metrics}})
    assert work() == initial


def test_mixed_scan_and_model_match_selection_without_conflating_raw_or_invalid_cache():
    duplicate = {"id": "dupe", "module": "duplicate_groups", "reason_prompt": "对重复原因分类 {payload}"}
    raw = {"id": "raw", "module": "sample_records"}
    basic = {"id": "every", "module": "count_total"}
    cache = {"dupe": {"all_theme_rows": []}, "raw": {"rows": []}, "every": {"approximate": True}}
    cfg = [duplicate, raw, basic]
    base = {"es_index": "fixture", "data_profile": {}, "query": {"match_all": {}}}
    cold, _, _ = inspect_metric_work(None, ("dupe", "raw", "every"), cfg, base)
    assert cold == {"metric": "dupe", "work": "scan", "model": True, "reason": "not_verified"}
    warm, sample, bad = inspect_metric_work(None, ("dupe", "raw", "every"), cfg,
                                             {**base, "_verified_preview": cache})
    assert warm == {"metric": "dupe", "work": "reuse", "model": True, "reason": "verified"}
    assert sample["work"] != "reuse" and sample["reason"] == "raw_sample"
    assert bad["work"] != "reuse" and bad["reason"] == "incomplete"
    for flag in ({"status": "partial"}, {"rows_omitted": 3}, {"truncatedRowSets": ["rows"]},
                 {"_error": None}, {"complete": False}, {"rowset_coverage": {"rows": "limited"}}):
        assert not reusable_result(flag)


def test_explicit_negative_coverage_is_rejected_in_execution_and_old_formal_index(tmp_path):
    import hashlib

    from terminator.analysis.result_store import ResultStore
    from terminator.config.profile import metric_requirements_from_profile

    expected = {
        "unavailable": "unavailable", "denied": "unavailable",
        "partial": "incomplete", "unknown": "coverage_unknown",
    }
    definition = {"id": "every", "module": "count_total"}
    ctx = {"es_index": "fixture", "data_profile": {}, "query": {"match_all": {}}}
    for state, why in expected.items():
        for shape in ({"status": state}, {"rowset_coverage": {"items": state}},
                      {"complete": True, "rowset_coverage": {"items": state}}):
            result = {"total": -7, **shape}
            assert not reusable_result(result)
            assert inspect_metric_work(None, ("every",), [definition],
                {**ctx, "_verified_preview": {"every": result}})[0]["reason"] == why

    for good in ({"total": -7}, {"status": "empty", "items": []}, {"complete": True, "items": []},
                 {"rowset_coverage": {"items": "complete"}, "total": -7}):
        assert reusable_result(good)

    target = tmp_path / "profiles" / "stored"
    profile(target)
    cfg = read_profile(str(target))
    store = ResultStore(target, cfg, metric_requirements_from_profile(cfg), TerminatorAgent().settings)
    store.path.parent.mkdir(parents=True)
    key = store.key()
    assert key and key.metric_proofs
    counts = {mid: {"total": -7} for mid, _ in key.metric_proofs}
    counts["by_region"]["rowset_coverage"] = {"items": "unknown"}
    identity = b"stale-whole-configuration"
    content = json.dumps(["completed-deterministic-v1", counts]).encode()
    checksum = hashlib.sha256(content).hexdigest()
    store.path.write_bytes(identity + b"\n" + checksum.encode() + b"\n" + content)
    store.formal_index.write_text(json.dumps({"content": checksum, "metrics": dict(key.metric_proofs)}))
    # An earlier producer's explicit unknown value cannot become eligible
    # through the local proof index, nor can a dependent result bypass it.
    assert store.load_for_analysis(key, allow_checkpoint=True) == {"baseline": {"total": -7}}
