import re
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
from typing import Any

from terminator.api.profiles_io import _find_part_file, write_profile
from terminator.config.profile import clear_profile_caches, read_profile
from terminator.data.field_pool import NUMERIC_TYPES


class GroupConflict(ValueError):
    pass


_CONCRETE_INDEX = re.compile(r"[a-z0-9][a-z0-9_.-]{0,254}\Z", re.ASCII)


def _mapped_scalar(properties: dict, name: str) -> bool:
    spec = properties.get(name)
    if isinstance(spec, dict):
        return spec.get("index") is not False and spec.get("type") not in (None, "object", "nested", "alias")
    first, dot, rest = name.partition(".")
    parent = properties.get(first)
    return bool(dot and isinstance(parent, dict) and any(
        _mapped_scalar(children, rest) for key in ("properties", "fields")
        if isinstance(children := parent.get(key), dict)
    ))


def _source_properties(data: dict) -> dict | None:
    """One literal configured source, never an index discovery request."""
    from elasticsearch import ApiError, TransportError
    from terminator.config.settings import get_settings
    from terminator.data.es_client import create_es_client

    index = data.get("es_index")
    if not isinstance(index, str) or not _CONCRETE_INDEX.fullmatch(index):
        return None
    try:
        with create_es_client(get_settings()) as es:
            client = es.options(request_timeout=0.8, max_retries=0)
            mapping = client.indices.get_mapping(index=index, expand_wildcards="none")
            if set(mapping) != {index}:
                return None
            if data.get("connected_read_only") is True:
                # Metadata privileges alone do not establish a live read grant.
                proof = client.count(index=index, query={"match_none": {}})
                shards = proof.get("_shards") or {}
                if proof.get("terminated_early") or shards.get("failed") or not shards.get("total"):
                    return None
    except (ApiError, TransportError, OSError, ValueError):
        return None
    return (mapping[index].get("mappings") or {}).get("properties") or {}


def query_fields(data: dict, profile: Path | None = None) -> list[dict[str, str]]:
    """Metric candidates, independent of source file validation policy."""
    from terminator.data import dataset
    from terminator.data.derived_fields import DerivedFields
    from terminator.data.source import engine_of

    try:
        engine = engine_of(data)
    except ValueError:
        return []
    required = data.get("required_fields")
    required = [name for name in required if isinstance(name, str) and name.strip()] if isinstance(required, list) else []
    types = data.get("field_types")
    types = {k: v for k,v in types.items() if isinstance(k, str) and k.strip() and isinstance(v, str)} if isinstance(types, dict) else {}
    bound = data.get("connected_read_only") is True
    names = dict.fromkeys(required)
    if not bound:
        try:
            derived = DerivedFields(data).types
        except ValueError:
            derived = {}
    else:
        derived = {}
    candidates = {**dict.fromkeys(required, "string"), **derived, **types}
    if engine == "duckdb":
        planned = {name: candidates[name] for name in dict.fromkeys([*required, *derived])}
        try:
            schema = dataset.current(profile, data).schema if profile is not None else None
        except dataset.DatasetVersionUnavailable:
            schema = None
        if schema is None:
            visible = planned
        else:
            visible = {name: kind for name, kind in schema.items() if name in candidates and kind == candidates[name]}
    elif bound or candidates.keys() - names.keys():
        properties = _source_properties(data)
        if bound and properties is None:
            return []
        declared = types if bound else candidates
        # A managed offline editor may keep its historical required fields as
        # configuration candidates. Additional fields need positive live proof.
        visible = {name: kind for name, kind in declared.items()
                   if properties is not None and _mapped_scalar(properties, name)
                   or properties is None and not bound and name in names}
    else:
        visible = {name: candidates[name] for name in names}
    aliases = {f["name"]: f["alias"] for f in semantic_fields(data) if f.get("alias")}
    return [{"name": name, "type": kind, **({"alias": aliases[name]} if name in aliases else {})}
            for name, kind in visible.items()]


def group_fields(data: dict[str, Any], candidates=None) -> list[str]:
    roles = data.get("field_roles") or {}
    if candidates is None:
        candidates = query_fields(data)
    return [f["name"] for f in candidates if roles.get(f["name"]) not in ("calculate", "measure")
            and f["type"].lower() not in NUMERIC_TYPES]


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
                "alias": aliases.get(name, "") if aliases.get(name) != name else "",
                "format": str(formats.get(name) or ""),
                "key": stable,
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
        parts = _updated_parts(read_profile(str(backups)), metric_id, old_field, field, target)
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


def _updated_parts(cfg: dict[str, Any], metric_id: str, old_field: str, field: str, target: Path | None = None) -> dict[str, Any]:
    if field not in group_fields(cfg["data"], query_fields(cfg["data"], target)):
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
