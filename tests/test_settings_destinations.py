from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from terminator import llm_client
from terminator.api import yaml_io
from terminator.api.app import app
from terminator.config import settings


@pytest.fixture
def config(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    parent, local = tmp_path / ".env", project / ".env"
    for name in ("LLM_TIMEOUT_SECONDS", "ES_URL", "ES_INDEX", "ES_VERIFY_CERTS", "ES_USER", "ES_USERNAME", "ES_PASSWORD", "LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "_PROJECT_ROOT", project)
    monkeypatch.setattr(settings, "_REPO_ROOT", tmp_path)
    monkeypatch.setitem(settings.Settings.model_config, "env_file", (parent, local))
    monkeypatch.setattr(yaml_io, "_env_path", lambda: local)
    settings.get_settings.cache_clear()
    try:
        with TestClient(app) as client:
            yield client, parent, local
    finally:
        settings.get_settings.cache_clear()
        llm_client.reset_llm_client()


def assert_rejected(client: TestClient, path: Path, changes: dict):
    before = path.read_bytes() if path.exists() else None
    live = settings.get_settings()
    response = client.put("/api/settings", json={"settings": changes})
    assert response.status_code == 400
    assert (path.read_bytes() if path.exists() else None) == before
    assert settings.get_settings() is live
    assert set(path.parent.iterdir()) == ({path} if before is not None else set())
    return response


@pytest.mark.parametrize("overridden", ["LLM_API_KEY", "LLM_BASE_URL"])
def test_process_override_cannot_split_a_model_pair(config, monkeypatch, overridden):
    client, _, local = config
    current = {"LLM_BASE_URL": "https://original.invalid/v1", "LLM_API_KEY": "original"}
    monkeypatch.setenv(overridden, current[overridden])
    local.write_text("LLM_BASE_URL=https://original.invalid/v1\nLLM_API_KEY=original\n", encoding="utf-8")
    response = assert_rejected(client, local, {
        "LLM_BASE_URL": "https://replacement.invalid/v1", "LLM_API_KEY": "replacement",
    })
    assert "original" not in response.text and "replacement" not in response.text


def test_new_key_cannot_follow_a_different_process_endpoint(config, monkeypatch):
    client, _, local = config
    local.write_text("LLM_BASE_URL=https://project.invalid/v1\n", encoding="utf-8")
    monkeypatch.setenv("LLM_BASE_URL", "https://process.invalid/v1")
    assert_rejected(client, local, {"LLM_API_KEY": "replacement"})


def test_es_credentials_stay_with_the_configured_service(config):
    client, parent, local = config
    parent.write_text("ES_USER=reader\nES_PASSWORD=local-only\nES_URL=https://index.invalid\n", encoding="utf-8")
    response = assert_rejected(client, local, {"ES_URL": "https://other.invalid"})
    assert "local-only" not in response.text
    keep = client.put("/api/settings", json={"settings": {"ES_URL": "https://index.invalid/", "ES_INDEX": "new"}})
    assert keep.status_code == 200
    live = settings.get_settings()
    assert live.es_index == "new"
    current = client.get("/api/settings")
    assert "local-only" not in current.text
    effective = current.json()["effective"]
    assert effective["ES_URL"] == "https://index.invalid/"
    assert effective["ES_INDEX"] == live.es_index
    assert effective["ES_VERIFY_CERTS"] is live.es_verify_certs


def test_save_uses_exactly_the_reviewed_configuration(config):
    client, parent, local = config
    parent.write_text("LLM_API_KEY=parent\nLLM_MODEL=parent\n", encoding="utf-8")
    local.write_text("# preserve\nLLM_MODEL=child\nOTHER=untouched\n", encoding="utf-8")
    values = {"LLM_BASE_URL": "https://new.invalid/v1", "LLM_API_KEY": "test # part", "ES_URL": "http://localhost:9211"}
    response = client.put("/api/settings", json={"settings": values})
    assert response.status_code == 200
    live = settings.get_settings()
    assert live.llm_api_key == values["LLM_API_KEY"] and live.llm_base_url == values["LLM_BASE_URL"]
    assert live.es_url == values["ES_URL"] and live.llm_model == "child"
    assert "test # part" not in client.get("/api/settings").text
    assert "# preserve" in local.read_text(encoding="utf-8") and "OTHER=untouched" in local.read_text(encoding="utf-8")
    assert "test # part" not in parent.read_text(encoding="utf-8")
    kept = client.put("/api/settings", json={"settings": {"LLM_API_KEY": {"masked": True}, "LLM_MODEL": "another"}})
    assert kept.status_code == 200 and settings.get_settings().llm_api_key == values["LLM_API_KEY"]


def test_invalid_settings_do_not_echo_the_submitted_value(config):
    client, _, local = config
    response = assert_rejected(client, local, {"LLM_TIMEOUT_SECONDS": "do-not-echo"})
    assert "LLM_TIMEOUT_SECONDS" in response.text and "do-not-echo" not in response.text


def test_setting_fields_must_be_literal_values(config, monkeypatch):
    client, _, local = config
    monkeypatch.setenv("DAT_TEST_VALUE", "local-only")
    assert_rejected(client, local, {"LLM_MODEL": "${DAT_TEST_VALUE}"})
    assert "local-only" not in client.get("/api/settings").text


def test_literal_values_round_trip_and_masked_secret_is_kept(config):
    client, _, local = config
    local.write_text("LLM_API_KEY=unchanged\n", encoding="utf-8")
    path = r"folder\reports\team's output #1"
    changes = {"OUTPUTS_DIR": path, "LLM_API_KEY": {"masked": True}}
    response = client.put("/api/settings", json={"settings": changes})
    assert response.status_code == 200 and response.json()["written"] == 1
    assert client.get("/api/settings").json()["settings"]["OUTPUTS_DIR"]["value"] == path
    assert settings.get_settings().outputs_dir == path
    assert settings.get_settings().llm_api_key == "unchanged"


def test_failed_replace_keeps_configuration_and_removes_staging(config, monkeypatch):
    client, _, local = config
    local.write_text("LLM_MODEL=known\n", encoding="utf-8")

    def fail_replace(self, target):
        raise PermissionError("private file path")

    monkeypatch.setattr(type(local), "replace", fail_replace)
    response = assert_rejected(client, local, {"LLM_MODEL": "new"})
    assert "private file path" not in response.text


def test_change_when_new_key_is_masked_must_not_write(config):
    client, parent, local = config
    parent.write_text("LLM_API_KEY=previous\nLLM_BASE_URL=https://first.invalid\n", encoding="utf-8")
    assert_rejected(client, local, {"LLM_BASE_URL": "https://next.invalid", "LLM_API_KEY": {"masked": True}})
