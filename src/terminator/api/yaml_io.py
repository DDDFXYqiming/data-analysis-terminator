"""YAML / .env 读写工具。

关键约束：写回的 YAML 必须能被 load_profile() 重新读出且数据一致。
用 ruamel.yaml 保序 + allow_unicode，避免中文被转义成 \\uXXXX。
"""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

def _represent_none(representer, data):
    return representer.represent_scalar("tag:yaml.org,2002:null", "null")


_yaml = YAML(typ="safe", pure=True)
_yaml_w = YAML()
_yaml_w.default_flow_style = False
_yaml_w.allow_unicode = True
_yaml_w.indent(mapping=2, sequence=2, offset=0)
_yaml_w.representer.add_representer(type(None), _represent_none)


def dump_yaml(data: Any) -> str:
    buf = io.StringIO()
    _yaml_w.dump(data, buf)
    return buf.getvalue()


# round-trip 模式：保留注释、锚点、引号风格
_yaml_rt = YAML()
_yaml_rt.default_flow_style = False
_yaml_rt.allow_unicode = True
_yaml_rt.preserve_quotes = True
_yaml_rt.representer.add_representer(type(None), _represent_none)
# 缩进必须和 _yaml_w 一致（mapping=2, sequence=2, offset=0）：
# 否则注释是保住了，但整份文件会因缩进风格不同产生上千行 diff —— 那等于换了个问题。
_yaml_rt.indent(mapping=2, sequence=2, offset=0)


def _same_value(old: Any, new: Any) -> bool:
    """两个值语义上是否相同（用于「没变就别动」的判断）。

    round-trip 出来的节点是 CommentedSeq / CommentedMap，和普通 list / dict
    不是同一个类型，所以先归一化成纯 Python 结构再比。
    任何异常都当作「不同」—— 宁可多写一次，也不能漏改。
    """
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
    """给 round-trip 文档的 key 赋值，尽量不动没变的节点。

    两条约束叠在一起：

    1. **风格**：ruamel 的 round-trip 会保留原节点的风格，但直接赋普通 Python
       list 会把 `[a, b]` 展开成多行 —— 原文件里这种一行流式写法很常见。
    2. **锚点**：一旦重新赋值，`&id001` / `*id001` 的共享关系就断了，
       原本复用的 columns 会被展开成两份完整内容。

    所以容器类型逐键递归下去，只有真正变了的叶子才写回。整棵子树都没变时，
    原节点连同它的注释、锚点、风格一起留着。
    """
    old = doc.get(key) if isinstance(doc, dict) else None

    # 整棵子树都没变 → 原样留着
    if _same_value(old, val):
        return

    # 两边都是容器 → 递归到子键，别整块替换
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
                # 同位置、同形状 → 逐键合并，保住里面没变的部分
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
    try:
        doc = _yaml_rt.load(original_text)
    except Exception:
        return dump_yaml(new_value)

    if isinstance(doc, dict) and isinstance(new_value, dict):
        # 先删掉新值里没有的键，再逐键赋值
        for key in list(doc.keys()):
            if key not in new_value:
                del doc[key]
        for key, val in new_value.items():
            _assign_preserving_style(doc, key, val)
        buf = io.StringIO()
        _yaml_rt.dump(doc, buf)
        return buf.getvalue()

    # 顶层不是 dict：round-trip 没有可合并的锚点，退回普通 dump
    return dump_yaml(new_value)


def load_yaml_text(text: str) -> Any:
    return _yaml.load(text)


def load_yaml_file(path: Path) -> Any:
    return load_yaml_text(path.read_text(encoding="utf-8"))


# ---------- .env ----------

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
            # 协议排第一：它决定了下面 base_url 该填什么、key 怎么带。
            # 顺序照用户的实际决策顺序来，不是照代码里字段的声明顺序。
            "LLM_PROTOCOL",
            "LLM_BASE_URL",
            "LLM_MODEL",
            "PI_CHAT_MODEL",
            "LLM_API_KEY",
            "LLM_AUTH_TYPE",
            "LLM_TIMEOUT_SECONDS",
            "LLM_MAX_RETRIES",
            "LLM_REASONING_EFFORT",
        ],
    },
    {
        "key": "llm_report",
        "label": "报告模型",
        "fields": [
            "LLM_REPORT_ENABLED",
            "LLM_REPORT_TIMEOUT_SECONDS",
            "LLM_REPORT_MAX_RETRIES",
            "LLM_REPORT_MAX_TOKENS",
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


def setting_value(value: Any) -> str:
    if isinstance(value, dict):
        return "" if value.get("masked") else str(value.get("value") or "")
    return str(value) if value is not None else ""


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


# 有默认值、但可能还不在 `.env` 里的键。`read_env_masked` 只解析文件，
# 所以旧配置里缺的键会整行不出现在设置页上 —— 老用户升级后看不到新选项。
# 这里列一份兜底，值是 `Settings` 里的默认值。
_ENV_DEFAULTS: dict[str, str] = {
    "LLM_PROTOCOL": "openai-chat",
}


def _env_path() -> Path:
    return Path(__file__).resolve().parents[3] / ".env"


def read_env_masked() -> dict[str, Any]:
    path = _env_path()
    out: dict[str, Any] = {}
    if not path.is_file():
        # 不读文件，但下面补默认值那段照样要跑
        return _env_with_defaults(out)
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key not in SETTING_KEYS:
            continue
        if key in ("LLM_BASE_URL", "ES_URL"):
            value = safe_endpoint(value)
        if key in _SECRET_KEYS:
            out[key] = {"masked": True, "preview": f"***（{len(value)} 字符）" if value else "", "filled": bool(value)}
        else:
            out[key] = {"masked": False, "value": value, "filled": bool(value)}
    # 新增字段在旧 `.env` 里不存在。只读文件的实现会让它们在设置页上整行消失，
    # 于是「有这个选项」和「能改它」同时不成立 —— 用户升级后根本看不到新功能。
    # 这里给带默认值的键补一行空条目，页面照常渲染，值由后端默认值兜着。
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
    # 兜一层：`_ENV_DEFAULTS` 里可能有 groups 没列出的键（比如将来加的），别吞掉
    for key, default in _ENV_DEFAULTS.items():
        if key not in out:
            out[key] = {"masked": False, "value": default, "filled": False}
    return out


def write_env(values: dict[str, Any]) -> int:
    """把新值写回 .env，保留原有注释和未提及的键。"""
    path = _env_path()
    lines: list[str] = []
    seen: set[str] = set()
    if path.is_file():
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()

    out: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in values:
                incoming = values[key]
                if isinstance(incoming, dict):
                    # 脱敏占位未改动，保持原值
                    if incoming.get("masked"):
                        out.append(raw)
                        seen.add(key)
                        continue
                    incoming = incoming.get("value", "")
                out.append(f"{key}={incoming}")
                seen.add(key)
                continue
        out.append(raw)

    for key, incoming in values.items():
        if key in seen:
            continue
        if isinstance(incoming, dict):
            if incoming.get("masked"):
                continue
            incoming = incoming.get("value", "")
        out.append(f"{key}={incoming}")

    path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    return len(values)
