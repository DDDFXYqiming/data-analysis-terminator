"""Narrow profile changes attached to the editor's existing operation receipt."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from terminator.api.field_impact import DEFINITION_KEYS, SCAN_PARTS, describe_impact
from terminator.api.fields_io import normalize_fields
from terminator.api.group_field import semantic_fields
from terminator.config.profile import ProfileError, read_profile
from terminator.config.profile import _find_config_file

_CONFIG_PARTS = ("data", "metrics", "report", "render", "narrative")


def profile_display_name(cfg: dict[str, Any], name: str) -> str:
    title = str((cfg.get("report") or {}).get("title") or "")
    index = str((cfg.get("data") or {}).get("es_index") or "")
    return title.replace("{report_period}", "").strip() or index.strip() or name


def renamed_title(template: str, title: str) -> str:
    period = "{report_period}"
    if period not in template:
        return title
    parts = template.split(period)
    labels = [i for i, part in enumerate(parts) if part.strip()]
    if len(labels) == 1:
        i = labels[0]
        parts[i] = parts[i].replace(parts[i].strip(), title)
        return period.join(parts)
    return f"{period} {title}"


def validate_profile_files(target: Path) -> None:
    """Formal operations never follow externally linked configuration parts."""
    for part in _CONFIG_PARTS:
        path = _find_config_file(target, part)
        if path is not None and (path.is_symlink() or path.resolve() != path):
            raise HTTPException(409, "有配置文件不是此方案中的原文件，请从字段设置核对")


def title_change(target: Path, raw: object, *, strict_files: bool = True) -> tuple[str, str, dict[str, Any]]:
    if strict_files:
        validate_profile_files(target)
    name = target.name
    title = str(raw or "").strip()
    if not title:
        raise HTTPException(400, "显示名不能为空")
    if len(title) > 50:
        raise HTTPException(400, f"显示名最多 50 个字（现在 {len(title)} 个）")
    if bad := [ch for ch in title if ch in '/\\:*?"<>|' or ord(ch) < 32]:
        raise HTTPException(400, f"显示名不能包含这些字符：{' '.join(sorted(set(bad)))}")
    if ".." in title or "{report_period}" in title:
        raise HTTPException(400, "显示名不能包含 .. 或日期占位符 {report_period}")
    cfg = read_profile(str(target))
    report = dict(cfg.get("report") or {})
    previous = profile_display_name(cfg, name)
    if previous != title:
        for other in sorted(target.parent.iterdir()):
            if not other.is_dir() or other.name == name:
                continue
            try:
                if strict_files:
                    if other.is_symlink():
                        continue
                    validate_profile_files(other)
                other_title = profile_display_name(read_profile(str(other)), other.name)
            except (HTTPException, ProfileError, OSError, ValueError):
                continue
            if other_title.strip().lower() == title.lower():
                raise HTTPException(400, f"已经有 profile 叫这个名了：{other.name}")
        report["title"] = renamed_title(str(report.get("title") or ""), title)
    return previous, title, report


def _complex_reference(cfg: dict[str, Any], field: str) -> str | None:
    """Do not guess how to rewrite custom keyed or expression-based field references."""
    exact = {field, field + ".keyword"}
    token = re.compile(r"(?<![\w.])" + re.escape(field) + r"(?:\.keyword)?(?![\w.])")
    expression_keys = {"script", "script_source", "expression", "formula", "query_string", "simple_query_string"}

    def walk(node: Any, path: str, *, custom: bool = False, data_root: bool = False) -> str | None:
        if isinstance(node, dict):
            for key, entry in node.items():
                if data_root and key in DEFINITION_KEYS:
                    continue
                child = f"{path}.{key}"
                if key in exact:
                    return child
                if ref := walk(entry, child, custom=custom or key in expression_keys):
                    return ref
        elif isinstance(node, list):
            for index, entry in enumerate(node):
                if ref := walk(entry, f"{path}[{index}]", custom=custom):
                    return ref
        elif custom and isinstance(node, str) and node not in exact and token.search(node):
            return path
        return None

    for part in SCAN_PARTS:
        if ref := walk(cfg.get(part), part, data_root=part == "data"):
            return ref
    return None


def field_change(target: Path, field: str, action: str, raw: str) -> tuple[list[dict[str, Any]], list[str]]:
    validate_profile_files(target)
    cfg = read_profile(str(target))
    data = cfg.get("data") or {}
    raw_types = data.get("field_types") or {}
    fields = semantic_fields(data)
    index = next((i for i, row in enumerate(fields) if row["name"] == field), None)
    if index is None:
        raise HTTPException(404, "找不到指定字段，请先在字段设置核对实际名称")
    row = fields[index]
    key = {"rename": "name", "type": "type", "alias": "alias"}.get(action)
    value = raw.strip()
    if not key or (not value and key != "alias") or re.search(r"[\x00-\x1f]", value):
        raise HTTPException(400, "字段变更无效，请明确一个字段和新值")
    if key == "type":
        value = value.lower()
    if key == "name" and re.search(r"[/\\]", value):
        raise HTTPException(400, "字段名不能包含路径分隔符")
    if key == "alias" and value == field:
        value = ""
    old = str(row[key] or "")
    if value == old:
        raise HTTPException(400, "字段设置没有变化")
    if key == "name" and (value in raw_types or value + ".keyword" in raw_types):
        raise HTTPException(400, "新字段名与现有字段重复")

    # Use existing editor validation; never accept a model-supplied replacement table.
    old_roles = data.get("field_roles") or {}
    for item in fields:
        if item["name"] in old_roles:
            item["role"] = old_roles[item["name"]]
    try:
        if action == "rename":
            if ref := _complex_reference(cfg, field):
                raise HTTPException(409, f"有自定义字段引用 {ref}，请先在字段设置核对")
            if not row.get("key"):
                row["key"] = normalize_fields(fields)[index]["key"]
        if action == "alias":
            aliases = data.get("field_aliases") or {}
            if value in aliases and aliases[value] != field:
                raise ValueError("新来源表头与现有映射重复")
        row[key] = value
        fields = normalize_fields(fields)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error

    change = "retype" if action == "type" else "rename"
    usage = describe_impact(cfg, field, change=change, new_type=value if action == "type" else None, qualified=True)
    label = {"name": "字段名", "type": "字段类型", "alias": "来源表头"}[key]
    lines = [f"{label}　{field}：{old or '未设置'} → {value or '不单独指定'}"]
    for item in usage.get("byOwner", []):
        lines.append(f"{item['owner']}　有 {item['count']} 处引用")
    # Keep the canonical impact shape (including existing type restrictions and reference labels).
    references = usage.get("references") or []
    for ref in references[:30]:
        if isinstance(ref, dict):
            label = ref.get("label") or ref.get("path") or ref.get("name")
            if label:
                lines.append(f"引用　{label}")
    if len(references) > 30:
        lines.append(f"还有 {len(references)-30} 项可在字段设置查看")
    if action == "type" and usage.get("blockers"):
        raise HTTPException(409, "；".join(usage["blockers"]) + "，请在字段设置核对后调整")
    if action == "rename":
        lines.append("更新配置中的引用；不重命名数据源字段，不改已导入明细或历史成品。")
    elif action == "type":
        lines.append("仅更改配置的类型和后续映射，已入库数据不会重写。")
    else:
        lines.append("只改变以后导入时的来源表头映射，不改统计字段、已入库明细或历史成品。")
    return fields, lines
