from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import dotenv_values, set_key
from pydantic import AliasChoices, Field, ValidationError
from pydantic_settings import BaseSettings

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_REPO_ROOT = _PROJECT_ROOT.parent


class Settings(BaseSettings):

    es_url: str = Field(default="http://localhost:9200", alias="ES_URL")
    es_index: str = Field(default="example", alias="ES_INDEX")
    es_profile_bind_index: str | None = Field(default=None, alias="ES_PROFILE_BIND_INDEX")
    es_profile_migration_prefix: str | None = Field(default=None, alias="ES_PROFILE_MIGRATION_PREFIX")
    es_user: str | None = Field(
        default=None,
        validation_alias=AliasChoices("ES_USERNAME", "ES_USER"),
    )
    es_password: str | None = Field(default=None, alias="ES_PASSWORD")
    es_verify_certs: bool = Field(default=True, alias="ES_VERIFY_CERTS")
    es_intake_scan_rows: int = Field(default=4_000_000, ge=1, le=5_000_000, alias="ES_INTAKE_SCAN_ROWS")
    es_intake_page_rows: int = Field(default=4096, ge=1, le=10_000, alias="ES_INTAKE_PAGE_ROWS")
    es_intake_page_bytes: int = Field(default=4 * 1024**2, ge=256 * 1024, le=32 * 1024**2,
                                     alias="ES_INTAKE_PAGE_BYTES")
    es_intake_row_bytes: int = Field(default=1024**2, ge=64 * 1024, le=8 * 1024**2,
                                    alias="ES_INTAKE_ROW_BYTES")

    llm_base_url: str | None = Field(default=None, alias="LLM_BASE_URL")
    llm_model: str = Field(default="", alias="LLM_MODEL")
    llm_api_key: str | None = Field(default=None, alias="LLM_API_KEY")
    llm_protocol: str = Field(default="openai-chat", alias="LLM_PROTOCOL")
    llm_auth_type: str = Field(default="bearer", alias="LLM_AUTH_TYPE")
    llm_timeout_seconds: int = Field(default=120, alias="LLM_TIMEOUT_SECONDS")
    llm_context_window: int = Field(default=500_000, ge=8192, le=2_000_000, alias="LLM_CONTEXT_WINDOW")
    llm_reasoning_effort: str | None = Field(default=None, alias="LLM_REASONING_EFFORT")
    llm_disable_thinking: bool = Field(default=True, alias="LLM_DISABLE_THINKING")
    llm_chat_images: bool = Field(default=False, alias="LLM_CHAT_IMAGES")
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


def env_changes(values: dict[str, object]) -> dict[str, str]:
    changes = {}
    for key, value in values.items():
        if isinstance(value, dict):
            if value.get("masked"):
                continue
            value = value.get("value")
        changes[key] = str(value) if value is not None else ""
    return changes


def validate_model_connection(settings: Settings) -> None:
    from urllib.parse import urlsplit

    url = settings.llm_base_url or ""
    if url:
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError:
            raise ValueError("请检查模型地址和端口") from None
        if (
            parsed.scheme not in {"https", "http"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or any(ch.isspace() for ch in url)
        ):
            raise ValueError("请填写模型服务的 HTTP 或 HTTPS 地址，密钥请单独填写")
        if port == 0:
            raise ValueError("模型服务地址的端口无效")
    if settings.llm_protocol not in {"openai-chat", "openai-responses", "anthropic-messages"}:
        raise ValueError("请选择 OpenAI Chat、OpenAI Responses 或 Anthropic Messages 接口")
    if settings.llm_auth_type not in {"", "bearer", "x-server-param"}:
        raise ValueError("鉴权方式支持 bearer 或 x-server-param")
    if settings.llm_model and (not settings.llm_model.strip() or any(ch in settings.llm_model for ch in "\r\n\0")):
        raise ValueError("请填入模型服务提供的完整模型名")


def _check_destinations(
    current: Settings, candidate: Settings, changes: dict[str, str], saved: dict[str, str | None],
) -> None:
    def endpoint(url: str | None) -> str:
        return (url or "").strip().rstrip("/")

    for key, effective in (("ES_URL", candidate.es_url), ("LLM_BASE_URL", candidate.llm_base_url)):
        if key in changes and endpoint(changes[key]) != endpoint(effective):
            raise ValueError(f"{key} 由进程环境变量覆盖，请先核对启动配置")
    for key, effective in (
        ("LLM_MODEL", candidate.llm_model),
        ("LLM_PROTOCOL", candidate.llm_protocol),
        ("LLM_AUTH_TYPE", candidate.llm_auth_type),
        ("LLM_REASONING_EFFORT", candidate.llm_reasoning_effort or ""),
        ("LLM_TIMEOUT_SECONDS", str(candidate.llm_timeout_seconds)),
        ("LLM_CONTEXT_WINDOW", str(candidate.llm_context_window)),
    ):
        if key in changes and changes[key] != effective:
            raise ValueError(f"{key} 由进程环境变量覆盖，请先核对启动配置")
    if "LLM_CHAT_IMAGES" in changes and changes["LLM_CHAT_IMAGES"].lower() != str(candidate.llm_chat_images).lower():
        raise ValueError("图片输入由进程环境变量覆盖，请先核对启动配置")
    if any(k.startswith("LLM_") for k in changes):
        validate_model_connection(candidate)
    if "LLM_API_KEY" in changes:
        if changes["LLM_API_KEY"] != (candidate.llm_api_key or ""):
            raise ValueError("模型密钥由进程环境变量覆盖，请先核对启动配置")
        if saved.get("LLM_BASE_URL") and endpoint(saved["LLM_BASE_URL"]) != endpoint(candidate.llm_base_url):
            raise ValueError("模型地址与项目配置不一致，请先核对生效地址")
    if endpoint(current.llm_base_url) != endpoint(candidate.llm_base_url) and current.llm_api_key:
        if not changes.get("LLM_API_KEY", "").strip():
            raise ValueError("变更模型地址时请同时填写对应的密钥")
    if endpoint(current.es_url) != endpoint(candidate.es_url) and candidate.es_user and candidate.es_password:
        raise ValueError("Elasticsearch 已配置账号和密码，请在部署配置中一并修改地址与凭据")


@contextmanager
def staged_env(path: Path, changes: dict[str, str]) -> Iterator[Path]:
    for value in changes.values():
        if any(c in value for c in ("\n", "\r", "\0")) or "${" in value:
            raise ValueError("配置值必须为单行文本，不能包含环境变量引用")

    with TemporaryDirectory(dir=path.parent, prefix=".env.bak.") as private:
        staged = Path(private) / ".env"
        if path.exists():
            staged.write_bytes(path.read_bytes())
        for key, value in changes.items():
            set_key(staged, key, value)
        staged.chmod(0o600)
        saved = dotenv_values(staged, interpolate=False)
        if any(saved.get(key) != value for key, value in changes.items()):
            raise ValueError("配置值无法原样保存，请检查输入")
        try:
            current = get_settings()
            candidate = Settings(_env_file=(_REPO_ROOT / ".env", staged))
        except ValidationError as exc:
            fields = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
            raise ValueError("配置值不合法，请检查 " + "、".join(fields)) from None
        _check_destinations(current, candidate, changes, saved)
        yield staged


def validate_env_candidate(values: dict[str, object]) -> str | None:
    try:
        with staged_env(_PROJECT_ROOT / ".env", env_changes(values)):
            return None
    except (OSError, ValueError) as exc:
        return str(exc)
