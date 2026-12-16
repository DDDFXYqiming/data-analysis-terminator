from __future__ import annotations

import importlib
import json

from fastapi.testclient import TestClient


def _profile(root, name, *, title=None, index=None, metrics=None, report=None):
    target = root / name
    target.mkdir()
    (target / "report.yaml").write_text(report if report is not None else f"title: {json.dumps(title or '')}\n", encoding="utf-8")
    (target / "data.yaml").write_text(f"es_index: {index or ''}\n", encoding="utf-8")
    (target / "metrics.yaml").write_text(metrics if metrics is not None else "metrics: {}\n", encoding="utf-8")


def test_profile_listing_uses_only_summary_fields(tmp_path, monkeypatch):
    app_module = importlib.import_module("terminator.api.app")
    _profile(tmp_path, "titled", title="轻量标题")
    _profile(tmp_path, "fallback", title="", index="library_idx")
    _profile(tmp_path, "placeholder", title="{report_period}", index="fallback_idx")
    _profile(tmp_path, "missing_part")
    (tmp_path / "missing_part" / "metrics.yaml").unlink()
    _profile(tmp_path, "broken_report", report="title: [unterminated\n")
    _profile(tmp_path, "not_a_report", report="- list\n")
    (tmp_path / "README.txt").write_text("not a profile", encoding="utf-8")
    (tmp_path / ".hidden").mkdir()
    monkeypatch.setattr(app_module, "PROFILES_DIR", tmp_path)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("列表不能读取完整 Profile")

    monkeypatch.setattr(app_module, "load_profile", forbidden)
    response = TestClient(app_module.app).get("/api/profiles")
    assert response.status_code == 200
    assert response.json() == {
        "profiles": [
            {"name": "fallback", "description": "library_idx"},
            {"name": "placeholder", "description": "fallback_idx"},
            {"name": "titled", "description": "轻量标题"},
        ]
    }


def test_profile_listing_reflects_title_changes_without_a_cache(monkeypatch, tmp_path):
    app_module = importlib.import_module("terminator.api.app")
    _profile(tmp_path, "changed", title="旧标题")
    monkeypatch.setattr(app_module, "PROFILES_DIR", tmp_path)
    client = TestClient(app_module.app)
    assert client.get("/api/profiles").json()["profiles"][0]["description"] == "旧标题"
    (tmp_path / "changed" / "report.yaml").write_text("title: 新标题\n", encoding="utf-8")
    assert client.get("/api/profiles").json()["profiles"][0]["description"] == "新标题"
