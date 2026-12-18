"""Source authoring on the deployment's existing trust boundary."""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal

from elasticsearch import ApiError, TransportError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from terminator.config.settings import get_settings
from terminator.data.es_client import create_es_client
from terminator.data.field_pool import PoolFieldType

router = APIRouter(prefix="/api/profile-sources", tags=["profile sources"])
log = logging.getLogger("terminator.api")
_INDEX = re.compile(r"[a-z0-9][a-z0-9_.-]{0,254}\Z", re.ASCII)
_NAME = re.compile(r"[^\x00-\x20.*?,/#<>|\\:%]+\Z")
_ES_FIELDS: dict[str, PoolFieldType] = {
    "keyword": "keyword", "constant_keyword": "keyword", "text": "text",
    "byte": "integer", "short": "integer", "integer": "integer", "long": "number",
    "half_float": "float", "float": "float", "double": "float", "scaled_float": "number",
    "boolean": "boolean", "date": "datetime", "date_nanos": "datetime",
}


class ExistingIndexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    index: str = Field(min_length=1, max_length=255)


class IndexField(BaseModel):
    name: str
    type: PoolFieldType
    role: Literal["display", "calculate"]


class ExistingIndex(BaseModel):
    index: str
    fields: list[IndexField]


def bound_index(index: str, authorized: str) -> str:
    # This is an exact deployment grant, not an index browser or a resolver for
    # an index inferred from another profile (which may have restrictive filters).
    if not _INDEX.fullmatch(index):
        raise HTTPException(400, "请输入一个完整索引名，不支持别名目标、通配符或多索引")
    if index != authorized:
        raise HTTPException(403, "此索引不在部署已授权的连接范围。已有方案可复制其现有数据范围。")
    return index


def proposed_fields(properties: dict) -> list[IndexField]:
    fields: list[IndexField] = []
    for name, spec in properties.items():
        if not isinstance(name, str) or len(name) > 128 or not _NAME.fullmatch(name):
            continue
        if not isinstance(spec, dict) or spec.get("index") is False:
            continue
        kind = _ES_FIELDS.get(spec.get("type"))
        if kind is None:
            continue
        role = "display" if kind in ("keyword", "text", "boolean") else "calculate"
        fields.append(IndexField(name=name, type=kind, role=role))
    return sorted(fields, key=lambda f: f.name)[:256]


def inspect_existing_index(index: str) -> ExistingIndex:
    settings = get_settings()
    # ES_INDEX is a fallback, never a grant. Deployment explicitly opts in.
    target = bound_index(index, settings.es_profile_bind_index or "")
    try:
        with create_es_client(settings) as es:
            client = es.options(request_timeout=3, max_retries=0)
            mapping = client.indices.get_mapping(index=target, expand_wildcards="none")
            # A concrete index returns its own key. Do not allow alias rolls,
            # multi-index expressions, mapping under a different concrete name.
            if set(mapping) != {target}:
                raise HTTPException(403, "此名称不是授权范围内的实际索引")
            # Confirm that the bound service can also query, not just read metadata.
            count = client.count(index=target, query={"match_none": {}})
            shards = count.get("_shards") or {}
            if count.get("terminated_early") or shards.get("failed") or not shards.get("total"):
                raise HTTPException(503, "索引查询权限或状态未能核实")
    except ApiError as exc:
        if exc.status_code in (401, 403, 404):
            raise HTTPException(403, "没有可核实的索引读取权限，或索引不可用") from None
        log.warning("authorized ES binding check failed: %s", type(exc).__name__)
        raise HTTPException(503, "暂时无法核对已配置的 Elasticsearch") from None
    except TransportError as exc:
        log.warning("authorized ES binding unavailable: %s", type(exc).__name__)
        raise HTTPException(503, "暂时无法核对已配置的 Elasticsearch") from None
    properties = (mapping[target].get("mappings") or {}).get("properties") or {}
    fields = proposed_fields(properties)
    if not fields:
        raise HTTPException(422, "没有可安全使用的顶层字段。复杂映射请沿用已有方案。")
    return ExistingIndex(index=target, fields=fields)


@router.post("/existing-index/check")
def check_existing_index(body: ExistingIndexRequest) -> ExistingIndex:
    return inspect_existing_index(body.index)


def verify_saved_source(data: dict, es=None) -> None:
    """An opt-in source must remain granted and a literal concrete index."""
    if data.get("connected_read_only") is not True:
        return
    settings = get_settings()
    index = data.get("es_index")
    if data.get("engine") != "elasticsearch" or not isinstance(index, str):
        raise HTTPException(403, "此方案已没有可核实的连接来源")
    target = bound_index(index, settings.es_profile_bind_index or "")

    def verify(client):
        mapping = client.options(request_timeout=3, max_retries=0).indices.get_mapping(
            index=target, expand_wildcards="none",
        )
        if set(mapping) != {target}:
            raise HTTPException(403, "已连接来源不再是授权的具体索引，未读取数据")

    try:
        if es is None:
            with create_es_client(settings) as client:
                verify(client)
        else:
            verify(es)
    except ApiError as exc:
        if exc.status_code in (401, 403, 404):
            raise HTTPException(403, "已连接索引不可读或授权已撤回") from None
        raise HTTPException(503, "暂时无法核对已连接索引") from None
    except TransportError:
        raise HTTPException(503, "暂时无法核对已连接索引") from None


class BlankStructureCopy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: str = Field(min_length=2, max_length=49)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class BlankStructure(BaseModel):
    profile: str
    title: str
    chapterCount: int
    sectionCount: int
    revision: str


def blank_structure(root: Path, name: str, operation_version: Callable[[Path], str]):
    """Snapshot only an empty, plain local draft. Never copy its directory."""
    from terminator.api import operations, profiles_io
    from terminator.business_rules import rule_revision
    from terminator.config.profile import ProfileError, read_profile
    from terminator.data import dataset
    from terminator.data.link_sources import auxiliary_current
    from terminator.report_history import scan_history

    target = operations.target_for(root, name)
    if name.startswith("."):
        raise HTTPException(404, "未找到可用方案")

    def blocked(reason):
        raise HTTPException(409, reason + "；原方案未改变，可返回编辑或使用迁移预检。")

    parts = {f"{part}{ext}" for part in profiles_io.PARTS for ext in (".json", ".yaml", ".yml")}
    try:
        if any(p.is_symlink() or not p.is_file() or p.name not in parts for p in target.iterdir()):
            blocked("草稿另有文件或受支持范围外的设置，不能只复制结构")
        before = operation_version(target)
        cfg = read_profile(str(target))
        data = cfg["data"]
        if data.get("engine") != "duckdb" or data.get("adapter") != "field_pool" or not data.get("portable"):
            blocked("仅可从尚未导入的本地空白草稿复制结构")
        basic = {"engine", "adapter", "portable", "dataset_id", "timezone", "required_fields",
                 "field_types", "field_aliases", "field_roles"}
        if data.keys() - basic:
            blocked("草稿有时间范围、筛选、其他来源或定制字段规则，不能只复制结构")
        if (dataset.versions(target, data) or auxiliary_current(target, data)
                or rule_revision(target) or scan_history(root.parent / "outputs", profile=name)):
            blocked("已有本地数据、数据规则或归档，不能只复制结构")
        if cfg.get("narrative") or cfg["metrics"].get("metrics") or cfg["metrics"].keys() - {"metrics"}:
            blocked("此草稿已有指标或自动生成内容，不能只复制结构")

        report = cfg["report"]
        render = cfg.get("render") or {}
        chapters = report.get("chapters") or []
        templates = render.get("content_templates") or {}
        sections = templates.get("sections") or {}
        if (report.keys() - {"title", "outputs", "chapters", "heading_titles"}
                or render.keys() - {"theme", "content_templates"}
                or templates.keys() - {"report_title", "sections"}):
            blocked("草稿含定制报告或排版设置，不能只复制结构")
        theme = render.get("theme") or {}
        if theme.keys() - {"name", "primary_color"}:
            blocked("草稿的主题依赖自定义资源，不能只复制结构")
        outputs = report.get("outputs") or {}
        for kind, members in outputs.items():
            if kind not in {"markdown", "html", "docx"} or not isinstance(members, list):
                blocked("草稿含台账或定制输出，不能只复制结构")
            for member in members:
                filename = member.get("filename")
                if (member.keys() - {"filename", "key", "chapter"} or not isinstance(filename, str)
                        or not filename or PurePosixPath(filename).name != filename
                        or PureWindowsPath(filename).name != filename or filename in {".", ".."}):
                    blocked("草稿含自定义输出路径，不能只复制结构")
        chapter_keys = {"id", "number", "title", "summary", "guide", "overview", "sections"}
        section_keys = {"id", "title", "renderer", "metrics", "intro", "findings"}
        ids = set()
        for chapter in chapters:
            if chapter.keys() - chapter_keys or chapter.get("summary"):
                blocked("章节包含自定义摘要或引用，不能只复制结构")
            for section in chapter.get("sections") or []:
                if (section.keys() - section_keys or section.get("metrics") or section.get("findings")
                        or section.get("renderer", "table_section") != "table_section"):
                    blocked("小节有数据或自定义渲染引用，不能只复制结构")
                ids.add(section["id"])
        for sid, section in sections.items():
            if sid not in ids or section.keys() - {"blocks"}:
                blocked("有独立小节配置或模板引用，不能只复制结构")
            for block in section.get("blocks") or []:
                if (block.get("type") not in {"text", "template"} or block.get("metric")
                        or block.keys() - {"id", "type", "metric", "title", "text"}
                        or not isinstance(block.get("text"), str)
                        or re.search(r"[{}]|!\[|<\s*\w", block["text"])):
                    blocked("含数据块、外部引用或变量，不能只复制结构")
        if before != operation_version(target):
            blocked("草稿在核对时发生变化，请重新核对")
    except (AttributeError, KeyError, TypeError, ValueError, OSError, ProfileError) as exc:
        raise HTTPException(409, "无法核实草稿是否只能复制结构；未创建方案") from exc

    summary = BlankStructure(profile=name, title=str(report.get("title") or name),
                             chapterCount=len(chapters), sectionCount=len(ids), revision=before)
    return summary, cfg
