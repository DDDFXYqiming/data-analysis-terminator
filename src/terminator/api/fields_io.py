from __future__ import annotations

import re
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
from typing import Any

from terminator.api.profiles_io import _find_part_file, write_profile
from terminator.api.field_impact import rename_references
from terminator.api.group_field import semantic_fields
from terminator.config.profile import clear_profile_caches, read_profile
from terminator.data.field_pool import FIELD_TYPES as FIELD_TYPES, NUMERIC_TYPES

#: 字段用途。`display` = 用来分组/展示，`calculate` = 用来计算。
FIELD_ROLES = ("display", "calculate", "dimension", "measure")

FIELD_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y年%m月%d日",
    "%Y-%m",
    "%Y/%m",
    "%Y年%m月",
    "%d/%m/%Y",
    "%m/%d/%Y",
)


class FieldsConflict(ValueError):
    """磁盘上的配置在这期间被改过。"""


def _clean_name(raw: Any) -> str:
    return str(raw if raw is not None else "").strip()


def _clean_alias(raw: Any) -> str:
    return str(raw if raw is not None else "").strip()


def _normalize_type(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if not value:
        raise ValueError("字段类型不能为空")
    if value not in FIELD_TYPES:
        raise ValueError(f"不支持的字段类型：{value}（可选：{'、'.join(FIELD_TYPES)}）")
    return value


def _normalize_role(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if not value:
        return "display"
    if value not in FIELD_ROLES:
        raise ValueError(f"不支持的字段用途：{value}（可选：{'、'.join(FIELD_ROLES)}）")
    return {"dimension": "display", "measure": "calculate"}.get(value, value)


def normalize_fields(raw_fields: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_fields, list):
        raise ValueError("fields 必须是数组")
    if not raw_fields:
        raise ValueError("至少保留一个字段；要清空请删除整个字段定义")

    out: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    aliases: dict[str, int] = {}
    keys: dict[str, int] = {}

    for index, item in enumerate(raw_fields, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 行不是有效的字段")
        name = _clean_name(item.get("name"))
        if not name:
            raise ValueError(f"第 {index} 行的字段名为空")
        # 去空格后重名 —— 这是最容易发生的一种（复制粘贴常带尾随空格）
        if name in seen:
            raise ValueError(f"第 {index} 行与第 {seen[name]} 行字段名重复：{name}")
        seen[name] = index

        if name in aliases:
            raise ValueError(f"第 {index} 行字段名「{name}」与第 {aliases[name]} 行的来源表头冲突")
        alias = _clean_alias(item.get("alias"))
        if alias:
            if alias == name:
                # 别名和本名相同没有意义，但也无害；不报错，只是不单独记
                alias = ""
            elif alias in seen and seen[alias] != index:
                raise ValueError(f"第 {index} 行的来源表头「{alias}」与第 {seen[alias]} 行的字段名冲突")
            elif alias in aliases:
                raise ValueError(f"第 {index} 行的来源表头「{alias}」与第 {aliases[alias]} 行重复")
            else:
                aliases[alias] = index

        type_name = _normalize_type(item.get("type"))
        fmt = str(item.get("format") or "").strip()
        if fmt:
            # 格式只对日期有意义。别的类型配了格式是前端该拦的事，
            # 但既然后端是权威，就在这儿明确说不要，而不是静默存下来。
            if type_name != "datetime":
                raise ValueError(f"第 {index} 行：只有日期类型能配格式（当前是 {type_name}）")
            if fmt not in FIELD_DATE_FORMATS:
                raise ValueError(
                    f"第 {index} 行：不支持的日期格式「{fmt}」"
                    f"（可选：{'、'.join(FIELD_DATE_FORMATS)}）"
                )

        default_value = _clean_scalar(item.get("default"))
        sample_value = _clean_scalar(item.get("sample"))
        if default_value != "":
            # 必填 + 默认值是硬冲突：必填的意思是「源数据必须有这一列」，
            # 给它一个默认值等于把「缺失」悄悄补上，用户永远发现不了数据不全。
            # 直接报错，而不是二选一取一个 —— 那两种取法都会让人以为配好了。
            if bool(item.get("required")):
                raise ValueError(
                    f"第 {index} 行：必填字段「{name}」不能配默认值"
                    "（会把缺失悄悄补上，掩盖源数据不全）"
                )
            problem = _check_value_fits(default_value, type_name, fmt)
            if problem:
                raise ValueError(f"第 {index} 行：默认值{problem}")

        raw_key = _clean_key(item.get("key"))
        if raw_key:
            stable_key = raw_key
            if stable_key in keys:
                raise ValueError(
                    f"第 {index} 行的稳定标识「{stable_key}」与第 {keys[stable_key]} 行重复"
                )
        else:
            stable_key = _derive_key(name)
            if stable_key in keys:
                base = stable_key
                n = 2
                while f"{base}_{n}" in keys:
                    n += 1
                stable_key = f"{base}_{n}"
        keys[stable_key] = index

        out.append(
            {
                "name": name,
                "key": stable_key,
                "type": type_name,
                "role": _normalize_role(item.get("role")),
                "required": bool(item.get("required")),
                "alias": alias,
                "format": fmt,
                "default": default_value,
                "sample": sample_value,
                "notEmpty": bool(item.get("notEmpty")),
            }
        )
    return out


def _clean_scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return str(value).strip()


def _check_value_fits(value: str, type_name: str, fmt: str) -> str:
    """默认值能不能放进这一列。返回空串表示没问题，否则返回问题描述。"""
    if type_name in NUMERIC_TYPES:
        try:
            parse = int if type_name == "integer" else float
            parse(str(value).replace(",", ""))
        except ValueError:
            return f"「{value}」不是数字"
        return ""
    if type_name == "datetime":
        # 日期只认「看起来像日期」的形状，不在这里做全量解析 ——
        # 导入时会用真正的解析器，这里挡的是「明显填错」。
        import re

        pattern = {
            "%Y-%m-%d": r"^\d{4}-\d{1,2}-\d{1,2}$",
            "%Y/%m/%d": r"^\d{4}/\d{1,2}/\d{1,2}$",
            "%Y年%m月%d日": r"^\d{4}年\d{1,2}月\d{1,2}日$",
            "%Y-%m": r"^\d{4}-\d{1,2}$",
            "%Y/%m": r"^\d{4}/\d{1,2}$",
            "%Y年%m月": r"^\d{4}年\d{1,2}月$",
            "%d/%m/%Y": r"^\d{1,2}/\d{1,2}/\d{4}$",
            "%m/%d/%Y": r"^\d{1,2}/\d{1,2}/\d{4}$",
        }.get(fmt or "%Y-%m-%d", r"^\d{4}[-/]?\d{1,2}[-/]?\d{1,2}$")
        if not re.match(pattern, str(value).strip()):
            return f"「{value}」不符合日期格式 {fmt or '%Y-%m-%d'}"
        return ""
    return ""


def _clean_key(value: Any) -> str:
    key = str(value or "").strip()
    if not key:
        return ""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError(f"稳定标识「{key}」只能用字母、数字和下划线，且不能以数字开头")
    return key


def _derive_key(name: str) -> str:
    base = re.sub(r"[^0-9A-Za-z_]+", "_", name).strip("_") or "field"
    if base[0].isdigit():
        base = f"f_{base}"
    return base


def _apply_fields(data: dict[str, Any], fields: list[dict[str, Any]]) -> dict[str, Any]:
    """在**完整**的 data 对象上定点替换四个键，其余原样保留。"""
    updated = dict(data)
    updated["field_types"] = {f["name"]: f["type"] for f in fields}
    updated["field_roles"] = {f["name"]: f["role"] for f in fields}
    updated["required_fields"] = [f["name"] for f in fields if f["required"]]

    non_empty = [f["name"] for f in fields if f.get("notEmpty")]
    if non_empty:
        updated["no_empty_fields"] = non_empty
    else:
        updated.pop("no_empty_fields", None)

    alias_map = {(f["alias"] or f["name"]): f["name"] for f in fields}
    if any(f["alias"] for f in fields):
        updated["field_aliases"] = alias_map
    else:
        updated.pop("field_aliases", None)

    format_map = {f["name"]: f["format"] for f in fields if f.get("format")}
    if format_map:
        updated["field_formats"] = format_map
    else:
        updated.pop("field_formats", None)

    key_map = {f["name"]: f["key"] for f in fields if f.get("key")}
    if key_map:
        updated["field_keys"] = key_map
    else:
        updated.pop("field_keys", None)

    defaults = {f["name"]: f["default"] for f in fields if f.get("default") not in (None, "")}
    if defaults:
        updated["field_defaults"] = defaults
    else:
        updated.pop("field_defaults", None)

    samples = {f["name"]: f["sample"] for f in fields if f.get("sample") not in (None, "")}
    if samples:
        updated["field_samples"] = samples
    else:
        updated.pop("field_samples", None)
    return updated


def write_fields(target: Path, raw_fields: Any) -> dict[str, Any]:
    fields = normalize_fields(raw_fields)
    if target.resolve() != target or not target.is_dir():
        raise ValueError(f"profile 不存在: {target.name}")

    data_path = _find_part_file(target, "data")
    if data_path is None:
        raise ValueError("这份档案还没有 data 配置")

    with TemporaryDirectory(dir=target) as temp:
        stage = Path(temp)
        # `read_profile` 要求五个 part 齐备才肯读（它不做「缺一个也能凑合」）。
        # 所以备份目录里要**放齐全套原件**，而不是只放我要改的那一个 ——
        # 否则一进来就报 `Missing required profile part: metrics.json`。
        backups = stage / "original"
        backups.mkdir()
        originals: dict[str, Path] = {}
        for part in ("data", "metrics", "report", "render", "narrative"):
            found = _find_part_file(target, part)
            if found is not None:
                copy2(found, backups / found.name)
                originals[part] = found

        cfg = read_profile(str(backups))
        if "data" not in cfg:
            raise ValueError("这份档案还没有 data 配置")

        old_names = list((cfg["data"].get("field_types") or {}))
        new_names = [f["name"] for f in fields]
        # 只在「两边数量相等且允许一一对应」时推断改名：用户可能是删了两列又加了两列，
        # 那种情况没有对应关系，硬配会把引用改到不相干的字段上。
        renames: dict[str, str] = {}
        if len(old_names) == len(new_names):
            # 用「编辑后仍保留的名字」做锚点，按位置对不上的情况直接放弃配对。
            kept = set(old_names) & set(new_names)
            dropped = [n for n in old_names if n not in kept]
            added = [n for n in new_names if n not in kept]
            if len(dropped) == len(added) and len(dropped) <= 2:
                renames = dict(zip(dropped, added))

        cfg["data"] = _apply_fields(cfg["data"], fields)
        to_write: dict[str, Any] = {"data": cfg["data"]}
        if renames:
            changed, moved = rename_references(cfg, renames)
            for part in changed:
                to_write[part] = cfg[part]
            renamed_count = moved
        else:
            renamed_count = 0

        # stage 里放**所有要写的 part** 的原件；其余不参与写出。
        for part in to_write:
            found = _find_part_file(target, part)
            if found is not None:
                copy2(found, stage / found.name)
        names = write_profile(stage, to_write)

        replaced: list[Path] = []
        try:
            # 并发保护：磁盘上那份 data 还是我读到的样子吗？
            if (target / data_path.name).read_bytes() != (backups / data_path.name).read_bytes():
                raise FieldsConflict("配置已更改，请重新加载后再保存")
            for name in names:
                (stage / name).replace(target / name)
                replaced.append(target / name)
        except Exception:
            for path in reversed(replaced):
                backup = backups / path.name
                if backup.exists():
                    copy2(backup, path)
            raise
        finally:
            clear_profile_caches()

    clear_profile_caches()
    saved = read_profile(str(target))
    return {
        "ok": True,
        "written": names,
        "fields": semantic_fields(saved["data"]),
        # 改了几处引用。0 表示没改名，或改的名字没有任何引用。
        "renamedRefs": renamed_count,
    }
