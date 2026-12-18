"""YAML / .env 读写工具。

关键约束：写回的 YAML 必须能被 load_profile() 重新读出且数据一致。
用 ruamel.yaml 保序 + allow_unicode，避免中文被转义成 \\uXXXX。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from ruamel.yaml import YAML

from terminator.config.settings import env_changes, staged_env


def _represent_none(representer, data):
    return representer.represent_scalar("tag:yaml.org,2002:null", "null")


def _writer(*, preserve_quotes: bool = False) -> YAML:
    writer = YAML()
    writer.default_flow_style = False
    writer.allow_unicode = True
    writer.preserve_quotes = preserve_quotes
    writer.indent(mapping=2, sequence=2, offset=0)
    writer.representer.add_representer(type(None), _represent_none)
    return writer


def dump_yaml(data: Any) -> str:
    buf = io.StringIO()
    _writer().dump(data, buf)
    return buf.getvalue()


def _same_value(old: Any, new: Any) -> bool:
    def plain(x: Any) -> Any:
        if isinstance(x, dict):
            return {k: plain(v) for k, v in x.items()}
        if isinstance(x, list):
            return [plain(v) for v in x]
        return x

    try:
        return plain(old) == plain(new)
    except Exception:
        return False


def _assign_preserving_style(doc: Any, key: Any, val: Any) -> None:
    old = doc.get(key) if isinstance(doc, dict) else None

    if _same_value(old, val):
        return

    if isinstance(val, dict) and isinstance(old, dict):
        for k in list(old.keys()):
            if k not in val:
                del old[k]
        for k, v in val.items():
            _assign_preserving_style(old, k, v)
        return

    if isinstance(val, list) and isinstance(old, list):
        from ruamel.yaml.comments import CommentedSeq

        seq = CommentedSeq()
        if getattr(old, "fa", None) is not None and old.fa.flow_style():
            seq.fa.set_flow_style()
        for i, item in enumerate(val):
            if i < len(old) and isinstance(item, (dict, list)) and isinstance(old[i], type(item)):
                merged = old[i]
                _assign_preserving_style({"v": merged}, "v", item)
                seq.append(merged)
            else:
                seq.append(item)
        doc[key] = seq
        return

    if isinstance(val, dict):
        from ruamel.yaml.comments import CommentedMap

        mapping = CommentedMap()
        if getattr(old, "fa", None) is not None and old.fa.flow_style():
            mapping.fa.set_flow_style()
        for k, v in val.items():
            mapping[k] = v
        doc[key] = mapping
        return

    doc[key] = val


def update_yaml_preserving_comments(original_text: str, new_value: Any) -> str:
    """把 new_value 写回 original_text 的 YAML，尽量保住注释。

    做法是在原文档上就地改，而不是重新构造：
    - 顶层是 dict：只增删改 new_value 里出现的键，其余键（连同它们的注释）原样留着
    - 其他形状（顶层 list / 标量）：没有「按 key 合并」的语义，整体替换

    保不住的情况明确退化——宁可丢注释，也不能写出结构不对的文件。
    """
    writer = _writer(preserve_quotes=True)
    try:
        doc = writer.load(original_text)
    except Exception:
        return dump_yaml(new_value)

    if isinstance(doc, dict) and isinstance(new_value, dict):
        for key in list(doc.keys()):
            if key not in new_value:
                del doc[key]
        for key, val in new_value.items():
            _assign_preserving_style(doc, key, val)
            if key == "ledgers" and isinstance(val, dict) and list(doc[key]) != list(val):
                for name in val:
                    doc[key].move_to_end(name)
        buf = io.StringIO()
        writer.dump(doc, buf)
        return buf.getvalue()

    return dump_yaml(new_value)


def load_yaml_text(text: str) -> Any:
    return YAML(typ="safe", pure=True).load(text)


def load_yaml_file(path: Path) -> Any:
    return load_yaml_text(path.read_text(encoding="utf-8"))


ENV_GROUPS: list[dict[str, Any]] = [
    {
        "key": "es",
        "label": "Elasticsearch",
        "fields": ["ES_URL", "ES_INDEX", "ES_VERIFY_CERTS"],
    },
    {
        "key": "llm",
        "label": "模型服务",
        "fields": [
            "LLM_PROTOCOL",
            "LLM_BASE_URL",
            "LLM_MODEL",
            "LLM_CHAT_IMAGES",
            "LLM_API_KEY",
            "LLM_AUTH_TYPE",
            "LLM_TIMEOUT_SECONDS",
            "LLM_CONTEXT_WINDOW",
            "LLM_REASONING_EFFORT",
        ],
    },
    {
        "key": "io",
        "label": "导入与输出",
        "fields": ["IMPORT_BATCH_SIZE", "OUTPUTS_DIR", "LOGS_DIR"],
    },
    {
        "key": "upload",
        "label": "报告上传",
        "fields": ["UPLOAD_REPORT_ENABLED", "SFTP_UPLOAD_DIR"],
    },
]

_SECRET_KEYS = {"LLM_API_KEY", "ES_PASSWORD", "SFTP_PASSWORD", "LLM_ALT_API_KEY"}
SETTING_KEYS = frozenset(key for group in ENV_GROUPS for key in group["fields"])


def safe_endpoint(value: str | None) -> str:
    from urllib.parse import urlsplit, urlunsplit

    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        if not parsed.hostname or parsed.scheme not in ("http", "https"):
            return ""
        return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], parsed.path, "", ""))
    except ValueError:
        return ""


_ENV_DEFAULTS: dict[str, str] = {
    "LLM_PROTOCOL": "openai-chat",
    "LLM_CHAT_IMAGES": "false",
}


def _env_path() -> Path:
    return Path(__file__).resolve().parents[3] / ".env"


def read_env_masked() -> dict[str, Any]:
    path = _env_path()
    out: dict[str, Any] = {}
    if not path.is_file():
        return _env_with_defaults(out)
    for key, raw in dotenv_values(path, interpolate=False).items():
        value = raw or ""
        if key not in SETTING_KEYS:
            continue
        if key in ("LLM_BASE_URL", "ES_URL"):
            value = safe_endpoint(value)
        if key in _SECRET_KEYS:
            out[key] = {"masked": True, "preview": f"***（{len(value)} 字符）" if value else "", "filled": bool(value)}
        else:
            out[key] = {"masked": False, "value": value, "filled": bool(value)}
    return _env_with_defaults(out)


def _env_with_defaults(out: dict[str, Any]) -> dict[str, Any]:
    for group in ENV_GROUPS:
        for key in group.get("fields") or []:
            if key in out:
                continue
            default = _ENV_DEFAULTS.get(key, "")
            if key in _SECRET_KEYS:
                out[key] = {"masked": True, "preview": "", "filled": False}
            else:
                out[key] = {"masked": False, "value": default, "filled": bool(default)}
    for key, default in _ENV_DEFAULTS.items():
        if key not in out:
            out[key] = {"masked": False, "value": default, "filled": False}
    return out


def write_env(values: dict[str, Any]) -> int:
    """把新值写回 .env，保留原有注释和未提及的键。"""
    if values.keys() - SETTING_KEYS:
        raise ValueError("只允许修改设置页列出的选项")
    changes = env_changes(values)
    if not changes:
        return 0
    from terminator.config.settings import get_settings

    live = get_settings()
    # Carrying a declaration to a different model/service requires an explicit new choice.
    identity = {
        "LLM_BASE_URL": (live.llm_base_url or "").rstrip("/"),
        "LLM_MODEL": live.llm_model,
        "LLM_PROTOCOL": live.llm_protocol,
    }
    if live.llm_chat_images and "LLM_CHAT_IMAGES" not in changes and any(
        key in changes and (changes[key].strip().rstrip("/") if key == "LLM_BASE_URL" else changes[key].strip())
        != current for key, current in identity.items()
    ):
        changes["LLM_CHAT_IMAGES"] = "false"
    path = _env_path()
    with staged_env(path, changes) as staged:
        staged.replace(path)
    return len(changes)
