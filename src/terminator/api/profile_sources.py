"""Source authoring on the deployment's existing trust boundary."""
from __future__ import annotations

import logging
import re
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
