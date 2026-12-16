import importlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from terminator.analysis.metrics import _registry
from terminator.api import modules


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
    }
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
        "parts": {"data": {}, "metrics": {"metrics": []}}, "fields": [], "groupFields": [],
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
    monkeypatch.setattr(profile, "_LISTING_LOADER", None)
    assert client.get("/api/profiles").json() == expected
    monkeypatch.setattr(profile, "_LISTING_LOADER", getattr(yaml, "CSafeLoader", None))
    report.write_text("title: '{report_period}'\nchapters: []\n", encoding="utf-8")
    assert client.get("/api/profiles").json()["profiles"][0]["description"] == "fallback_index"
    report.write_text("title: 有标题\nchapters: [\n", encoding="utf-8")
    assert client.get("/api/profiles").json() == {"profiles": []}
