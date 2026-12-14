from __future__ import annotations

import importlib

import pytest


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    # 包 `terminator.api` 的 `__init__` 把 `app` 指向 FastAPI **实例**，
    # 所以必须按完整模块路径导入模块本身。
    app_module = importlib.import_module("terminator.api.app")
    return TestClient(app_module.app)


def test_settings_items_do_not_gain_null_preview(client):
    r = client.get("/api/settings")
    assert r.status_code == 200, r.text
    data = r.json()

    plain = [k for k, v in data["settings"].items() if not v.get("masked")]
    assert plain, "至少应该有几个不脱敏的项，否则这个测试没意义"

    for key in plain:
        item = data["settings"][key]
        assert "value" in item, f"{key} 是不脱敏项，必须给 value"
        assert "preview" not in item, (
            f"{key} 不该有 preview —— 它不脱敏。"
            "多出来的是 Pydantic 补的 null，说明 exclude_none 掉了"
        )


def test_settings_masked_items_give_preview_not_value(client):
    """脱敏项只给 `preview`，不给原值。

    这条是安全约束：`.env` 里的 key 不该经这个接口出去。
    """
    r = client.get("/api/settings")
    data = r.json()

    masked = [k for k, v in data["settings"].items() if v.get("masked")]
    for key in masked:
        item = data["settings"][key]
        assert "preview" in item, f"{key} 脱敏项必须有 preview（长度提示）"
        assert "value" not in item, f"{key} 脱敏项不能带原值"


def test_modules_keep_required_keys(client):
    r = client.get("/api/modules")
    assert r.status_code == 200, r.text
    modules = r.json()["modules"]
    assert modules, "模块清单不该为空"

    for m in modules:
        for key in ("name", "params", "output_fields", "requires_llm"):
            assert key in m, f"{m.get('name')} 缺 {key}"
        assert isinstance(m["params"], list)
        assert isinstance(m["output_fields"], list)
        assert isinstance(m["requires_llm"], bool)


def test_openapi_has_real_response_schemas(client):
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]

    for path in (
        "/api/modules",
        "/api/profiles",
        "/api/settings",
        "/api/reports/preview",
    ):
        schema = paths[path]["get"]["responses"]["200"]["content"]["application/json"][
            "schema"
        ]
        assert "$ref" in schema, (
            f"{path} 的响应还是空壳（{schema}）——"
            "说明 response_model 没挂上，或者挂的模型没有字段"
        )


def test_settings_only_return_public_options(client, tmp_path, monkeypatch):
    from terminator.api import yaml_io

    env = tmp_path / ".env"
    env.write_text(
        "LLM_API_KEY=dummy-private-value\nLLM_ALT_API_KEY=dummy-private-value\n"
        "SFTP_PASSWORD=dummy-private-value\nES_PASSWORD=dummy-private-value\n"
        "OTHER_KEY=dummy-private-value\nES_URL=http://user:dummy-private-value@localhost:9200/?auth=dummy-private-value\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(yaml_io, "_env_path", lambda: env)
    response = client.get("/api/settings")
    assert response.status_code == 200
    assert "dummy-private-value" not in response.text
    fields = response.json()["settings"]
    assert fields.keys() <= yaml_io.SETTING_KEYS
    assert fields["LLM_API_KEY"]["masked"] is True
    assert "value" not in fields["LLM_API_KEY"]
    assert fields["ES_URL"]["value"] == "http://localhost:9200/"


def test_saved_key_stays_with_configured_service(client, monkeypatch):
    from terminator.config import settings

    configured = settings.get_settings().model_copy(
        update={"llm_base_url": "https://one.invalid", "llm_api_key": "dummy-private-value"}
    )
    monkeypatch.setattr(settings, "get_settings", lambda: configured)
    values = {"LLM_BASE_URL": "https://two.invalid", "LLM_API_KEY": {"masked": True}}
    check = client.post("/api/settings/test-connection", json={"kind": "model", "settings": values})
    assert check.status_code == 400
    assert client.put("/api/settings", json={"settings": values}).status_code == 400
    assert client.put("/api/settings", json={"settings": {"OTHER_KEY": "example"}}).status_code == 400
    assert client.put("/api/settings", json={"settings": {"ES_INDEX": "a\nb"}}).status_code == 400
