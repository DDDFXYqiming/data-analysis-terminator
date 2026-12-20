from copy import deepcopy
from importlib import import_module

from fastapi.testclient import TestClient

from terminator.api import metric_check, profiles_io
from terminator.config.profile import clear_profile_caches, metric_requirements_from_profile
from terminator.report_findings import capture, note_check, recorded_review, summarize


def configuration():
    names = [f"m{i:02}" for i in range(42)]
    columns = [{"key": "site", "label": "地点"}, {"key": "volume", "label": "数量"}]
    ledgers = {}
    for i, metric in enumerate(names):
        sheet = {"sheet_name": f"工作表{i + 1:02}", "rows": "items", "columns": columns}
        if i < 2:
            sheet["reconciliation"] = [{"label": f"规则{i + 1}", "actual": {"kind": "sum", "column": "volume"},
                                       "control": {"kind": "metric", "metric": "independent", "field": "total"}}]
        ledgers[f"ledger{i + 1:02}"] = {"metric": metric, "sheets": [sheet]}
    return {"data": {"es_index": "synthetic-mapping"},
            "metrics": {"metrics": [
                *({"id": name, "module": "terms_distribution", "field": "retired" if name == "m00" else "site"}
                  for name in names), {"id": "independent", "module": "count_total"}]},
            "report": {"chapters": [{"id": "a", "title": "首章", "sections": [{"id": "a1", "title": "首节", "metrics": ["m00"]}]},
                                    {"id": "b", "title": "对照章", "sections": [{"id": "b1", "title": "对照节", "metrics": ["m00"]}]}]},
            "render": {"ledgers": ledgers, "content_templates": {"sections": {"b1": {"blocks": [
                {"type": "text", "text": "控制 {independent::total:int}；旧比照 {m00::items}。"}]}}}}}


def check(config, folder, monkeypatch, fields=None):
    folder.mkdir(exist_ok=True)
    profiles_io.write_profile(folder, config)
    clear_profile_caches()
    mocked = {"site": "keyword", "retired": "keyword"} if fields is None else fields
    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda *_: mocked)
    return metric_check.run_preflight(str(folder))


def test_42_actual_workbooks_share_one_independent_control_and_keep_all_locations(tmp_path, monkeypatch):
    config = configuration()
    result = check(config, tmp_path, monkeypatch)
    assert result["status"] == "passed"
    assert result["checked"]["referenced"] == 43
    assert metric_requirements_from_profile(config).ids.count("independent") == 1
    refs = metric_check._referenced_metrics(config)["independent"]
    assert any("对照节" in ref and "total" in ref for ref in refs)
    assert any("ledger01" in ref and "工作表01" in ref and "规则1" in ref for ref in refs)
    assert any("ledger02" in ref and "工作表02" in ref and "规则2" in ref for ref in refs)

    missing_field = check(config, tmp_path, monkeypatch, {"site": "keyword"})
    assert missing_field["status"] == "blocked"
    where = next(f["where"] for f in missing_field["findings"] if f["kind"] == "missing_field")
    assert any("首节" in ref for ref in where)
    assert any("对照节" in ref and "字段「items」" in ref for ref in where)
    assert any("工作表01" in ref for ref in where)


def test_missing_or_wrong_control_reports_local_bindings_not_internal_failure(tmp_path, monkeypatch):
    cfg = configuration()
    absent = deepcopy(cfg)
    absent["metrics"]["metrics"].pop()
    bad = deepcopy(cfg)
    bad["render"]["ledgers"]["ledger01"]["sheets"][0]["reconciliation"][0]["control"]["field"] = "obsolete_count"
    for invalid, target in ((absent, "total"), (bad, "obsolete_count")):
        result = check(invalid, tmp_path, monkeypatch)
        assert result["status"] == "blocked"
        control = next(f for f in result["findings"] if f["kind"] == "invalid_reconciliation")
        assert control["severity"] == "blocking" and control["target"] == "independent"
        assert "工作表01" in control["where"][0] and "规则1" in control["where"][0] and target in control["where"][0]
        if invalid is absent:
            missing = next(f for f in result["findings"] if f["kind"] == "missing_metric")
            assert any("规则2" in where for where in missing["where"])


def test_shared_public_preflight_distinguishes_unavailable_and_internal_error(tmp_path, monkeypatch):
    app = import_module("terminator.api.app")
    folder = tmp_path / "saved"
    check(configuration(), folder, monkeypatch)
    monkeypatch.setattr(app, "PROFILES_DIR", tmp_path)
    endpoint = "/api/profiles/saved/metric-check"
    monkeypatch.setattr(metric_check, "_es_mapping_fields", lambda *_: None)
    with TestClient(app.app) as client:
        report = client.get(endpoint).json()
        assert report["status"] == "incomplete" and report["ok"] is True
        monkeypatch.setattr(metric_check, "check_profile", lambda *_: 1 / 0)
        report = client.get(endpoint).json()
    assert report["status"] == "failed" and not report["ok"]
    assert report["findings"][0]["kind"] == "check_failed"


def test_history_decodes_only_explicit_manual_category_and_preflight_state():
    from types import SimpleNamespace

    entries = {}
    section = SimpleNamespace(id="s", title="本期")
    with capture({}, entries):
        note_check(section, "注释", "m", kind="manual_review", reference="固定数字", reason="需复核", category="fixed_number")
        note_check(section, "旧说明", "m", kind="manual_review", reference="旧记录", reason="需复核")
    review = summarize({}, entries)
    first, old = review["checks"]
    assert first["category"] == "fixed_number" and "category" not in old
    back = recorded_review({"mock": False, "finding_review": {**review, "preflight": "failed"}})
    assert back["preflight"] == "failed" and back["checks"] == review["checks"]
    assert "preflight" not in recorded_review({"mock": False, "finding_review": review})
