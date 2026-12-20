"""Profile 的 JSON <-> YAML 互转。

约束：写回的 YAML 必须能被 load_profile() 重新读出，且结构等价。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from terminator.api.yaml_io import (
    dump_yaml,
    load_yaml_text,
    update_yaml_preserving_comments,
)

PARTS = ("data", "metrics", "report", "render", "narrative")

_EXT_ORDER = (".yaml", ".yml", ".json")


def _find_part_file(profile_dir: Path, part: str) -> Path | None:
    for ext in _EXT_ORDER:
        candidate = profile_dir / f"{part}{ext}"
        if candidate.is_file():
            return candidate
    return None


def profile_to_json(cfg: dict[str, Any], profile_dir: Path) -> dict[str, Any]:
    """把 load_profile() 的结果转成前端友好的 JSON。"""
    out: dict[str, Any] = {"name": profile_dir.name, "parts": {}, "raw": {}, "files": {}}
    for part in PARTS:
        value = cfg.get(part)
        path = _find_part_file(profile_dir, part)
        if path is not None:
            out["files"][part] = path.name
        if value is None:
            out["parts"][part] = None
            continue
        cleaned = {k: v for k, v in value.items() if not k.startswith("_")}
        out["parts"][part] = cleaned
        if path is not None:
            try:
                out["raw"][part] = path.read_text(encoding="utf-8")
            except OSError:
                out["raw"][part] = ""
    return out


def write_profile(profile_dir: Path, body: dict[str, Any], *,
                  before_replace: Callable[[], None] | None = None, _atomic_part: str = "render") -> list[str]:
    """把前端提交的 JSON 写回 YAML，返回写了哪些部分。

    支持两种入参：
    - {parts: {data: {...}, ...}}  只写 parts 里出现且非 None 的
    - {data: {...}, ...}           直接以 part 名为顶层键
    """
    parts = body.get("parts") if isinstance(body.get("parts"), dict) else {
        k: body.get(k) for k in PARTS if k in body
    }
    if not isinstance(parts, dict):
        raise ValueError("缺少 parts")

    if before_replace is not None and (_atomic_part not in {"render", "metrics"} or set(parts) != {_atomic_part}):
        raise ValueError("一次原子保存仅允许替换一个获准的配置文件")
    if isinstance(parts.get("render"), dict):
        from terminator.render.number_display import validate_display_config
        from terminator.render.table_rank_window import validate_rank_windows
        from terminator.render.word_pagination import validate_pagination

        validate_display_config(parts["render"])
        validate_rank_windows(parts["render"])
        validate_pagination(parts["render"])
    written: list[str] = []
    for part in PARTS:
        if part not in parts:
            continue
        value = parts[part]
        if value is None:
            continue
        if not isinstance(value, (dict, list)):
            raise ValueError(f"part {part} 必须是对象")

        existing = _find_part_file(profile_dir, part)
        ext = existing.suffix if existing is not None else (".json" if part in ("data", "metrics", "report") else ".yaml")
        target = profile_dir / f"{part}{ext}"

        if ext == ".json":
            text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        else:
            text = (
                update_yaml_preserving_comments(existing.read_text(encoding="utf-8"), value)
                if existing is not None
                else dump_yaml(value)
            )
            if load_yaml_text(text) != value:
                text = dump_yaml(value)
                if load_yaml_text(text) != value:
                    raise ValueError(f"part {part} 往返校验失败（YAML 序列化丢信息）")
        if before_replace is not None:
            from terminator.data.revisions import atomic_write

            atomic_write(target, text.encode("utf-8"), before_replace=before_replace)
        else:
            target.write_text(text, encoding="utf-8")
        written.append(target.name)
    return written


def write_shared_rule_metrics(profile_dir: Path, metrics: dict, *, before_replace: Callable[[], None]) -> list[str]:
    """The formal shared-binding operation may replace just the metrics part."""
    return write_profile(profile_dir, {"metrics": metrics}, before_replace=before_replace, _atomic_part="metrics")
