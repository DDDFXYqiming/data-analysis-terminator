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
        if name in seen:
            raise ValueError(f"第 {index} 行与第 {seen[name]} 行字段名重复：{name}")
        seen[name] = index

        if name in aliases:
            raise ValueError(f"第 {index} 行字段名「{name}」与第 {aliases[name]} 行的来源表头冲突")
        alias = _clean_alias(item.get("alias"))
        if alias:
            if alias == name:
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
    if type_name in NUMERIC_TYPES:
        try:
            parse = int if type_name == "integer" else float
            parse(str(value).replace(",", ""))
        except ValueError:
            return f"「{value}」不是数字"
        return ""
    if type_name == "datetime":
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


def _apply_one_field(data: dict[str, Any], old: str, action: str, row: dict[str, Any]) -> dict[str, Any]:
    """Only change the selected field; keep explicitly stored sibling metadata, even for legacy profiles."""
    updated = dict(data)
    if action == "type":
        updated["field_types"] = {**(data.get("field_types") or {}), old: row["type"]}
        return updated
    aliases = data.get("field_aliases") or {}
    canonical = {k: v for k, v in aliases.items() if v == old}
    legacy = aliases.get(old)
    inverse = isinstance(legacy, str) and legacy not in (data.get("field_types") or {})
    if action == "alias":
        mapping = dict(aliases)
        primary = next(reversed(canonical), None)
        if primary is not None:
            del mapping[primary]
        elif inverse:
            del mapping[old]
        if row["alias"]:
            mapping[row["alias"]] = old
        if mapping:
            updated["field_aliases"] = mapping
        else:
            updated.pop("field_aliases", None)
        return updated

    new = row["name"]
    for property in ("field_types", "field_roles", "field_formats", "field_keys", "field_defaults", "field_samples"):
        if old in (data.get(property) or {}):
            updated[property] = {new if k == old else k: v for k, v in data[property].items()}
    # A derived field identity must not change when the user renames its label.
    if new not in (updated.get("field_keys") or {}):
        updated["field_keys"] = {**(updated.get("field_keys") or {}), new: row["key"]}
    for property in ("required_fields", "no_empty_fields"):
        if old in (data.get(property) or []):
            updated[property] = [new if item == old else item for item in data[property]]
    if canonical or inverse:
        updated["field_aliases"] = {new if inverse and k == old else k: new if v == old else v for k, v in aliases.items()}
    return updated


def write_fields(target: Path, raw_fields: Any, *, formal: tuple[str, str] | None = None) -> dict[str, Any]:
    fields = normalize_fields(raw_fields)
    if target.resolve() != target or not target.is_dir():
        raise ValueError(f"profile 不存在: {target.name}")

    data_path = _find_part_file(target, "data")
    if data_path is None:
        raise ValueError("这份方案还没有 data 配置")

    with TemporaryDirectory(dir=target) as temp:
        stage = Path(temp)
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
            raise ValueError("这份方案还没有 data 配置")

        old_names = list((cfg["data"].get("field_types") or {}))
        new_names = [f["name"] for f in fields]
        renames: dict[str, str] = {}
        if len(old_names) == len(new_names):
            kept = set(old_names) & set(new_names)
            dropped = [n for n in old_names if n not in kept]
            added = [n for n in new_names if n not in kept]
            if len(dropped) == len(added) and len(dropped) <= 2:
                renames = dict(zip(dropped, added))

        if formal is None:
            cfg["data"] = _apply_fields(cfg["data"], fields)
        else:
            old, action = formal
            row = next((item for item in fields if item["name"] == renames.get(old, old)), None)
            if old not in old_names or row is None or (action == "rename" and set(renames) != {old}) or (action != "rename" and renames):
                raise FieldsConflict("待确认的字段已变化，请核对正式配置")
            cfg["data"] = _apply_one_field(cfg["data"], old, action, row)
            if action == "rename" and old + ".keyword" not in old_names:
                renames[old + ".keyword"] = row["name"] + ".keyword"
        to_write: dict[str, Any] = {"data": cfg["data"]}
        if renames:
            changed, moved = rename_references(cfg, renames)
            for part in changed:
                to_write[part] = cfg[part]
            renamed_count = moved
        else:
            renamed_count = 0

        for part in to_write:
            found = _find_part_file(target, part)
            if found is not None:
                copy2(found, stage / found.name)
        names = write_profile(stage, to_write)

        replaced: list[Path] = []
        try:
            if (target / data_path.name).read_bytes() != (backups / data_path.name).read_bytes():
                raise FieldsConflict("配置已更改，请重新加载后再保存")
            if formal is not None and any(
                (present := _find_part_file(target, part)) != originals.get(part)
                or (present is not None and present.read_bytes() != (backups / present.name).read_bytes())
                for part in ("data", "metrics", "report", "render", "narrative")
            ):
                raise FieldsConflict("正式配置已变化，请重新核对影响")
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
        "renamedRefs": renamed_count,
    }
