import importlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from terminator.analysis.metrics import _registry
from terminator.api import modules


def test_parallel_yaml_round_trips_keep_each_profiles_own_values_and_comments():
    from terminator.api.yaml_io import dump_yaml, load_yaml_text, update_yaml_preserving_comments

    start = Barrier(4)

    def save(index):
        doc = {"name": f"报表{index}", "rows": [{"id": n, "value": index} for n in range(80)]}
        start.wait(timeout=5)
        text = dump_yaml(doc)
        assert load_yaml_text(text) == doc
        doc["name"] += "（修改）"
        updated = update_yaml_preserving_comments(f"# 说明{index}\n" + text, doc)
        assert f"# 说明{index}" in updated
        assert load_yaml_text(updated) == doc

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(save, range(4)))


def test_profile_yaml_matches_fallback_and_rejects_object_construction(tmp_path, monkeypatch):
    import yaml
    from terminator.config import profile

    part = tmp_path / "render.yaml"
    part.write_text("label: &label '001'\nrow: [*label, 0, true, null, 2026-01-01]\n", encoding="utf8")
    expected = yaml.safe_load(part.read_text(encoding="utf8"))
    for parser in (getattr(yaml, "CSafeLoader", None), None):
        monkeypatch.setattr(profile, "_SAFE_LOADER", parser)
        assert profile._load_config_file(part) == expected
    part.write_text("name: !!python/tuple [1, 2]\n", encoding="utf8")
    for parser in (getattr(yaml, "CSafeLoader", None), None):
        monkeypatch.setattr(profile, "_SAFE_LOADER", parser)
        with pytest.raises(yaml.YAMLError):
            profile._load_config_file(part)


@pytest.fixture
def fixture_profile(tmp_path, monkeypatch):
    app_module = importlib.import_module("terminator.api.app")
    target = tmp_path / "demo"
    target.mkdir()
    for part, data in {
        "data": {
            "es_index": "isolated_fixture",
            "required_fields": ["category", "amount"],
            "field_types": {"category": "keyword", "amount": "float"},
            "field_aliases": {"分类": "category", "价格": "amount"},
        },
        "metrics": {"metrics": [
            {"id": "by_category", "module": "terms_distribution", "field": "category", "size": 10},
        ], "corrections": {"unused": {"count": 1}}},
        "report": {"title": "Acceptance fixture", "chapters": []},
        "render": {"content_templates": {"unused_padding": "mock" * 50_000}},
        "narrative": {"llm": {"internal_note": "fixture only"}},
    }.items():
        (target / f"{part}.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(app_module, "PROFILES_DIR", tmp_path)
    yield TestClient(app_module.app), app_module, target
    app_module.clear_profile_caches()


def test_editor_context_keeps_needed_values_but_does_not_build_full_detail(fixture_profile, monkeypatch):
    client, api, _ = fixture_profile
    full = client.get("/api/profiles/demo")
    assert full.status_code == 200, full.text
    detail = full.json()
    assert detail["raw"]["render"] and detail["parts"]["report"] and detail["revision"]

    def not_needed(*args, **kwargs):
        pytest.fail("the editor context must not build full detail or a write revision")

    monkeypatch.setattr(api.profiles_io, "profile_to_json", not_needed)
    monkeypatch.setattr(api, "_operation_version", not_needed)
    response = client.get("/api/profiles/demo/editor-context")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result == {
        "parts": {
            "data": {key: detail["parts"]["data"][key] for key in ("field_types", "required_fields")},
            "metrics": {"metrics": detail["parts"]["metrics"]["metrics"]},
        },
        "fields": detail["fields"],
        "groupFields": ["category"],
        "queryFields": [
            {"name": "category", "type": "keyword", "alias": "分类"},
            {"name": "amount", "type": "float", "alias": "价格"},
        ],
    }
    assert result["queryFields"] == detail["queryFields"]
    assert result["fields"][0]["alias"] == "分类"
    assert len(response.content) < len(full.content) / 100
    assert client.get("/api/profiles/missing/editor-context").status_code == 404


def test_editor_context_after_save_and_empty_field_pool(fixture_profile):
    client, _, _ = fixture_profile
    route = "/api/profiles/demo/editor-context"
    assert client.get(route).json()["parts"]["metrics"]["metrics"][0]["id"] == "by_category"
    response = client.put("/api/profiles/demo", json={"parts": {"data": {}, "metrics": {"metrics": []}}})
    assert response.status_code == 200, response.text
    assert client.get(route).json() == {
        "parts": {"data": {}, "metrics": {"metrics": []}}, "fields": [], "groupFields": [], "queryFields": [],
    }


def test_module_catalog_uses_current_registry_without_reconstructing_modules(monkeypatch):
    same = _registry.get_metric_modules().copy()

    def no_duplicate_discovery():
        pytest.fail("catalog must use the same installed registry as the executor")

    monkeypatch.setattr(_registry, "_discover_modules", no_duplicate_discovery)
    assert [item["name"] for item in modules.module_catalog()] == sorted(same)
    assert all(_registry.metric_module(name) is instance for name, instance in same.items())


def test_listing_preserves_title_alias_fallback_and_invalid_documents(fixture_profile, monkeypatch):
    import yaml
    from terminator.config import profile

    client, _, target = fixture_profile
    report = target / "report.yaml"
    data = target / "data.yaml"
    report.write_text("label: &label 各店报表\n<<: {title: *label}\nchapters: []\n", encoding="utf-8")
    data.write_text("es_index: fallback_index\n", encoding="utf-8")
    expected = {"profiles": [{"name": "demo", "description": "各店报表"}]}
    assert client.get("/api/profiles").json() == expected
    monkeypatch.setattr(profile, "_SAFE_LOADER", None)
    assert client.get("/api/profiles").json() == expected
    monkeypatch.setattr(profile, "_SAFE_LOADER", getattr(yaml, "CSafeLoader", None))
    report.write_text("title: '{report_period}'\nchapters: []\n", encoding="utf-8")
    assert client.get("/api/profiles").json()["profiles"][0]["description"] == "fallback_index"
    report.write_text("title: 有标题\nchapters: [\n", encoding="utf-8")
    assert client.get("/api/profiles").json() == {"profiles": []}
