import re
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
from typing import Any

from terminator.api.profiles_io import _find_part_file, write_profile
from terminator.config.profile import clear_profile_caches, read_profile
from terminator.data.field_pool import NUMERIC_TYPES, selected_fields


class GroupConflict(ValueError):
    pass


def group_fields(data: dict[str, Any]) -> list[str]:
    types = data.get("field_types") or {}
    roles = data.get("field_roles")
    out = []
    for name in selected_fields(data):
        role = (roles or {}).get(name)
        # 显式声明优先：配了 calculate 的列不进分组候选。
        if role in ("calculate", "measure"):
            continue
        if str(types.get(name) or "").lower() in NUMERIC_TYPES:
            continue
        out.append(name)
    return out


def semantic_fields(data: dict[str, Any]) -> list[dict[str, str]]:
    types = data.get("field_types") or {}
    roles = data.get("field_roles") or {}
    mapping = data.get("field_aliases") or {}
    aliases = {name: header for header, name in mapping.items() if isinstance(name, str) and name in types}
    for header, name in mapping.items():
        if header in types and isinstance(name, str) and name not in types:
            aliases.setdefault(header, name)
    formats = data.get("field_formats") or {}
    keys = data.get("field_keys") or {}
    defaults = data.get("field_defaults") or {}
    samples = data.get("field_samples") or {}
    required = set(data.get("required_fields") or [])
    no_empty = set(data.get("no_empty_fields") or [])
    out = []
    for name, raw_type in types.items():
        if not isinstance(name, str) or not name.strip():
            continue
        type_name = str(raw_type or "").lower()
        declared = roles.get(name)
        stable = str(keys.get(name) or "")
        if stable == name and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", stable):
            stable = ""
        role = "measure" if declared in ("calculate", "measure") or type_name in NUMERIC_TYPES else "dimension"
        out.append(
            {
                "name": name,
                "type": type_name,
                "role": role,
                "required": name in required,
                # 「来源表头」：Excel 里的列名常是英文或带空格，报告里要显示中文。
                # 和字段名分开，两者都要能改。
                "alias": aliases.get(name, "") if aliases.get(name) != name else "",
                "format": str(formats.get(name) or ""),
                "key": stable,
                # 默认值 / 示例值。**空串表示没配**，和 `0` / `false` 不同 ——
                # 后两者都是合法取值，所以这里必须原样带出字符串，不能 falsy 判断。
                "default": "" if name not in defaults else str(defaults.get(name)),
                "sample": "" if name not in samples else str(samples.get(name)),
                "notEmpty": name in no_empty,
            }
        )
    return out


def change_group_field(target: Path, metric_id: str, old_field: str, field: str) -> list[str]:
    with TemporaryDirectory(dir=target) as temp:
        stage = Path(temp)
        backups = stage / "original"
        backups.mkdir()
        for part in ("data", "metrics", "report", "render"):
            path = _find_part_file(target, part)
            if path is None:
                continue
            if path.resolve() != path:
                raise ValueError(f"配置文件是链接：{part}")
            copy2(path, backups / path.name)
        parts = _updated_parts(read_profile(str(backups)), metric_id, old_field, field)
        for part in parts:
            path = _find_part_file(backups, part)
            copy2(path, stage / path.name)
        names = write_profile(stage, parts)
        replaced = []
        try:
            for path in backups.iterdir():
                if (target / path.name).read_bytes() != path.read_bytes():
                    raise GroupConflict(f"{path.name} 已更改，请重新加载")
            for name in names:
                (stage / name).replace(target / name)
                replaced.append(name)
        except Exception:
            for name in reversed(replaced):
                (backups / name).replace(target / name)
            raise
        finally:
            clear_profile_caches()
        return names


def _updated_parts(cfg: dict[str, Any], metric_id: str, old_field: str, field: str) -> dict[str, Any]:
    if field not in group_fields(cfg["data"]):
        raise ValueError("只能选择字段池中用于展示的分类字段")
    matches = [m for m in cfg["metrics"]["metrics"] if m.get("id") == metric_id]
    if not metric_id or len(matches) != 1 or matches[0].get("module") != "terms_distribution":
        raise ValueError("找不到唯一的 terms_distribution 指标")
    metric = matches[0]
    if metric.get("field") != old_field:
        raise GroupConflict("指标的分组字段已更改，请重新加载")
    if old_field == field:
        return {}
    metric["field"] = field
    parts = {"metrics": cfg["metrics"]}
    if metric_id == "group_distribution":
        render = cfg.get("render") or {}
        sections = render.get("content_templates", {}).get("sections", {})
        for block in sections.get("group_summary", {}).get("blocks", []):
            columns = block.get("columns")
            if (block.get("type") == "table" and block.get("metric") == metric_id and columns
                    and columns[0].get("key") == "key" and columns[0].get("label") == old_field):
                columns[0]["label"] = field
                parts["render"] = render
        for chapter in cfg["report"].get("chapters", []):
            for section in chapter.get("sections", []):
                if (section.get("id") == "group_summary" and metric_id in section.get("metrics", [])
                        and section.get("title") == f"按{old_field}统计"):
                    section["title"] = f"按{field}统计"
                    parts["report"] = cfg["report"]
    return parts
