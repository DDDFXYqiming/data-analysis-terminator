from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_REPO_ROOT = _PROJECT_ROOT.parent


class Settings(BaseSettings):

    es_url: str = Field(default="http://localhost:9200", alias="ES_URL")
    es_index: str = Field(default="example", alias="ES_INDEX")
    es_user: str | None = Field(
        default=None,
        validation_alias=AliasChoices("ES_USERNAME", "ES_USER"),
    )
    es_password: str | None = Field(default=None, alias="ES_PASSWORD")
    es_verify_certs: bool = Field(default=True, alias="ES_VERIFY_CERTS")

    llm_base_url: str | None = Field(default=None, alias="LLM_BASE_URL")
    llm_model: str = Field(default="mimo-v2.5", alias="LLM_MODEL")
    pi_chat_model: str | None = Field(default=None, alias="PI_CHAT_MODEL")
    llm_api_key: str | None = Field(default=None, alias="LLM_API_KEY")
    llm_protocol: str = Field(default="openai-chat", alias="LLM_PROTOCOL")
    llm_auth_type: str = Field(default="bearer", alias="LLM_AUTH_TYPE")
    llm_timeout_seconds: int = Field(default=120, alias="LLM_TIMEOUT_SECONDS")
    llm_reasoning_effort: str | None = Field(default=None, alias="LLM_REASONING_EFFORT")
    llm_disable_thinking: bool = Field(default=True, alias="LLM_DISABLE_THINKING")
    llm_stream: bool = Field(default=False, alias="LLM_STREAM")

    report_profile: str | None = Field(default=None, alias="REPORT_PROFILE")

    outputs_dir: str = Field(default="outputs", alias="OUTPUTS_DIR")
    logs_dir: str = Field(default="logs", alias="LOGS_DIR")

    sftp_host: str = Field(default="", alias="SFTP_HOST")
    sftp_filename_prefix: str = Field(default="report", alias="SFTP_FILENAME_PREFIX")
    sftp_trace_glob: str = Field(default="", alias="SFTP_TRACE_GLOB")
    sftp_stats_glob: str = Field(default="", alias="SFTP_STATS_GLOB")
    sftp_port: int = Field(default=22, alias="SFTP_PORT")
    sftp_user: str = Field(default="", alias="SFTP_USER")
    sftp_password: str = Field(default="", alias="SFTP_PASSWORD")
    sftp_upload_dir: str = Field(default="/incoming/reports", alias="SFTP_UPLOAD_DIR")
    upload_report_enabled: bool = Field(default=False, alias="UPLOAD_REPORT_ENABLED")

    enable_schedule: bool = Field(default=False, alias="ENABLE_SCHEDULE")
    schedule_path: str | None = Field(default=None, alias="SCHEDULE_PATH")

    model_config = {
        "env_file": (_REPO_ROOT / ".env", _PROJECT_ROOT / ".env"),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
    }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()


def validate_env_candidate(values: dict[str, object]) -> str | None:
    import tempfile

    from .settings import _PROJECT_ROOT, _REPO_ROOT

    # 用当前两份 .env 作为底稿：只覆盖 values 里的键，其余保持现状，
    # 这样「改了 A、B 本来就有问题」这种情形也能被发现。
    base_lines: list[str] = []
    for path in (_REPO_ROOT / ".env", _PROJECT_ROOT / ".env"):
        if path.is_file():
            base_lines.extend(path.read_text(encoding="utf-8", errors="replace").splitlines())

    pending = {k: v for k, v in values.items()}
    merged: list[str] = []
    seen: set[str] = set()
    for raw in base_lines:
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in pending:
                incoming = pending[key]
                if isinstance(incoming, dict):
                    # 脱敏占位 = 不修改，沿用原行
                    if incoming.get("masked"):
                        merged.append(raw)
                        seen.add(key)
                        continue
                    incoming = incoming.get("value", "")
                merged.append(f"{key}={incoming}")
                seen.add(key)
                continue
        merged.append(raw)
    for key, incoming in pending.items():
        if key in seen:
            continue
        if isinstance(incoming, dict):
            if incoming.get("masked"):
                continue
            incoming = incoming.get("value", "")
        merged.append(f"{key}={incoming}")

    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".env", delete=False, encoding="utf-8"
    )
    try:
        handle.write("\n".join(merged) + "\n")
        handle.close()
        Settings(_env_file=handle.name)  # type: ignore[call-arg]
        return None
    except Exception as exc:  # noqa: BLE001
        return str(exc).replace("\n", " ")
    finally:
        import os

        try:
            os.unlink(handle.name)
        except OSError:
            pass

