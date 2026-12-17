from __future__ import annotations

from pydantic_settings import BaseSettings

from terminator.config import settings as settings_module


class _ProbeSettings(BaseSettings):
    value: str = "default"
    model_config = {"env_file_encoding": "utf-8", "extra": "ignore"}


def test_later_env_file_overrides(tmp_path):
    root = tmp_path / "root"
    sub = tmp_path / "sub"
    root.mkdir()
    sub.mkdir()
    (root / ".env").write_text("value=root_value\n", encoding="utf-8")
    (sub / ".env").write_text("value=sub_value\n", encoding="utf-8")

    s = _ProbeSettings(_env_file=(root / ".env", sub / ".env"))
    assert s.value == "sub_value"


def test_project_env_path_is_resolvable():
    assert settings_module._PROJECT_ROOT.is_dir()
    assert (settings_module._PROJECT_ROOT / "pyproject.toml").is_file()
    assert settings_module._PROJECT_ROOT.parent == settings_module._REPO_ROOT


def test_reload_settings_clears_the_lru_cache():
    settings_module.get_settings()
    assert settings_module.get_settings.cache_info().currsize == 1

    settings_module.reload_settings()
    info_after = settings_module.get_settings.cache_info()
    assert info_after.misses >= 1, "重载后应该产生一次 miss，说明缓存真的被清了"


def test_reset_llm_client_drops_the_singleton():
    from terminator import llm_client

    first = llm_client.get_llm_client()
    llm_client.reset_llm_client()
    second = llm_client.get_llm_client()
    assert first is not second, "重置后应该是新建的对象，而不是同一个单例"


def test_validate_env_candidate_rejects_bad_value():
    problem = settings_module.validate_env_candidate({"LLM_TIMEOUT_SECONDS": "not-a-number"})
    assert problem, "非法值应该返回错误说明"
    assert "LLM_TIMEOUT_SECONDS" in problem


def test_validate_env_candidate_accepts_good_value():
    assert settings_module.validate_env_candidate({"LLM_MODEL": "some/model"}) is None

