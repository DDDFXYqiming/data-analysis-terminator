"""Read a deployment-authorized ES month and append it to an existing report index."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from elasticsearch import ApiError, TransportError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from terminator.api import operations, preview_cache
from terminator.api.profile_sources import bound_index
from terminator.config.profile import ProfileError, read_profile
from terminator.config.settings import get_settings
from terminator.data.derived_fields import DerivedFields
from terminator.data.es_client import (
    IncompleteSearch, check_search_result, create_es_client, exact_hit_count, scroll_pages,
)
from terminator.data.field_pool import _typed_value
from terminator.data.revisions import digest, index_revision
from terminator.data.source import local

log = logging.getLogger("terminator.api")
MAX_ROWS = 100_000
MAX_BYTES = 64 * 1024**2
INDEX = re.compile(r"[a-z0-9][a-z0-9_.-]{0,254}", re.ASCII)
MONTH = r"^[0-9]{4}-(0[1-9]|1[0-2])$"
DATES = {"date", "date_nanos"}
# DAT file imports set this explicit format; it accepts the same ISO values
# used here while also supporting legacy stored local clock strings.
DATE_FORMATS = {None, "strict_date_optional_time||epoch_millis",
                "yyyy-MM-dd HH:mm:ss||strict_date_optional_time||epoch_millis"}
TEXT = {"keyword", "constant_keyword", "text"}
NUMERIC = {
    "byte", "short", "integer", "long", "half_float", "float", "double", "scaled_float",
}
TYPES = {**dict.fromkeys(TEXT, "keyword"), **dict.fromkeys(NUMERIC, "number"),
         **dict.fromkeys(DATES, "datetime"), "boolean": "boolean"}


class ESMonthSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: str = Field(min_length=1, max_length=255)
    month: str = Field(pattern=MONTH)


class ESMonthCommit(ESMonthSelection):
    review: str = Field(pattern=r"^[a-f0-9]{64}$")


class ESMonthSource(BaseModel):
    source: str
    target: str


class ESMonthField(BaseModel):
    target: str
    source: str | None = None
    handling: Literal["converted", "derived", "month"]


class ESMonthReview(BaseModel):
    source: str
    target: str
    month: str
    targetMonths: list[str]
    moreTargetMonths: bool
    fields: list[ESMonthField]
    issues: list[str]
    rows: int
    alreadyPresent: int
    estimatedNew: int
    review: str | None = None


class ESMonthReceipt(BaseModel):
    source: str
    target: str
    month: str
    rows: int
    added: int
    verified: int
    status: Literal["complete", "incomplete", "uncertain"]


@dataclass(frozen=True)
class Plan:
    review: ESMonthReview
    documents: dict[str, dict]
    missing: list[str]
    target_version: list | None
    source_version: list | None


def _exact_mapping(es, index: str) -> dict:
    result = es.indices.get_mapping(index=index, expand_wildcards="none")
    if set(result) != {index}:
        raise ValueError("来源和目标必须是已有的具体索引，不能使用别名或通配符")
    mapping = result[index]["mappings"]
    source = mapping.get("_source", {})
    if source.get("enabled") is False or source.get("mode") or source.get("includes") or source.get("excludes"):
        raise ValueError("索引未保留完整原始字段，不能安全追加")
    return mapping


def _index_settings(es, index: str, *, writing: bool = False) -> None:
    result = es.indices.get_settings(index=index, flat_settings=True, expand_wildcards="none")
    settings = result.get(index, {}).get("settings", {})
    if set(result) != {index} or settings.get("index.mapping.source.mode", "stored") != "stored":
        raise ValueError("索引未确认保留完整原始字段，不能安全追加")
    if writing and settings.get("index.final_pipeline", "_none") != "_none":
        raise ValueError("目标使用最终摄取管线，无法保证只写入指定目标与月份")


def _revision(es, index: str) -> list:
    revision = index_revision(es, index)
    if revision is None:
        raise ValueError("无法核实索引版本，暂不能安全追加")
    return revision


def _bounds(month: str) -> tuple[str, str]:
    start = date.fromisoformat(month + "-01")
    end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return start.isoformat(), end.isoformat()


def _month(value: object) -> str | None:
    if not isinstance(value, (str, int)):
        return None
    text = str(value)
    if len(text) == 6 and text.isascii() and text.isdecimal():
        text = text[:4] + "-" + text[4:]
    return text if re.fullmatch(MONTH, text) else None


def _month_query(field: str | None, partition: str | None, month: str, zone: str) -> dict:
    filters = []
    if field:
        start, end = _bounds(month)
        filters.append({"range": {field: {"gte": start, "lt": end, "time_zone": zone}}})
    if partition:
        filters.append({"terms": {partition: [month, month.replace("-", "")]}})
    if not filters:
        raise ValueError("来源需要可定位月份的日期列或月份列")
    return {"bool": {"should": filters, "minimum_should_match": 1}}


def _rows(es, index: str, query: dict, fields: list[str] | bool):
    pages = scroll_pages(es, index, {"query": query, "size": 1000, "sort": ["_doc"],
                                     "track_total_hits": True, "_source": fields})
    try:
        for page in pages:
            hits = page["hits"]
            total = exact_hit_count(hits)
            if total is None or total > MAX_ROWS:
                raise ValueError(f"选中月份超过 {MAX_ROWS:,} 行，未写入")
            yield from hits["hits"]
    finally:
        pages.close()


def _target_months(es, index: str, field: str, zone: str) -> tuple[list[str], bool]:
    response = es.search(index=index, size=0, allow_partial_search_results=False, aggregations={
        "months": {"composite": {"size": 121, "sources": [{"month": {"date_histogram": {
            "field": field, "calendar_interval": "1M", "format": "yyyy-MM", "time_zone": zone,
            "order": "desc",
        }}}]}},
    })
    check_search_result(response)
    buckets = response["aggregations"]["months"]["buckets"]
    return [item["key"]["month"] for item in buckets[:120]], len(buckets) > 120


def _type_spec(props: dict, name: str) -> str:
    spec = props[name]
    kind = spec.get("type")
    if (kind not in TYPES or spec.get("index") is False or (
        {"normalizer", "null_value", "script", "copy_to"} & spec.keys()
    ) or kind in DATES and (spec.get("format") not in DATE_FORMATS or spec.get("ignore_malformed"))):
        raise ValueError(f"字段「{name}」的现有映射不能安全追加")
    return kind


def _coerce(value, category: str, zone: str):
    if value is None:
        return None
    if category in ("keyword", "text", "string"):
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ValueError("需要单个文本值")
        value = str(value)
        if len(value.encode()) > 10_000:
            raise ValueError("文本过长")
        return value
    if category == "boolean":
        if type(value) is not bool:
            raise ValueError("需要布尔值")
        return value
    if category == "string_list":
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise ValueError("需要字符串列表")
        return [_coerce(item, "keyword", zone) for item in value]
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ValueError("需要单个标量")
    if category in {"date", "datetime", "integer", "number", "float"}:
        converted = _typed_value(value, category, zone)
        if category in {"number", "float"} and converted is not None:
            numeric = float(converted)
            if Decimal(str(numeric)) != converted:
                raise ValueError("超出可安全转换的数值精度")
            return numeric
        return converted
    raise ValueError("尚不支持此字段类型")


def _layout(data: dict, source: dict, target: dict, date_field: str, month_field: str):
    derive = DerivedFields(data)
    source_props = source.get("properties", {})
    target_props = target.get("properties", {})
    aliases = data.get("field_aliases") or {}
    declared = data.get("field_types") or {}
    names = set(data.get("required_fields") or ()) | set(declared) | set(derive.rules)
    names.update(data.get("identity_fields") or ())
    required = set(data.get("no_empty_fields") or ())
    names.update(required)
    names.update((date_field, month_field))
    for rule in derive.rules.values():
        names.update(rule[key] for key in ("source", "end") if key in rule)
    if len(names) > 256 or "" in names:
        raise ValueError("所需顶层字段过多或字段名为空")
    fields = []
    types = {}
    issues = []
    for name in sorted(names):
        options = sorted({name, *(key for key, value in aliases.items() if value == name)} & source_props.keys())
        handling = "derived" if name in derive.rules else "month" if name == month_field else "converted"
        origin = options[0] if len(options) == 1 else None
        fields.append(ESMonthField(target=name, source=origin if handling != "derived" else None, handling=handling))
        try:
            if name not in target_props:
                raise ValueError(f"目标缺少字段「{name}」，不自动修改索引映射")
            target_type = _type_spec(target_props, name)
            category = declared.get(name) or TYPES[target_type]
            if name == date_field and target_type not in DATES:
                raise ValueError(f"目标月份日期「{name}」需要标准 ES date 映射")
            if name == month_field and target_type != "keyword":
                raise ValueError(f"目标月份字段「{name}」需要 keyword 映射")
            if category in {"date", "datetime"} and target_type not in DATES | TEXT or (
                category in {"integer", "number", "float"} and target_type not in NUMERIC
            ) or category == "boolean" and target_type != "boolean" or (
                category in {"keyword", "text", "string", "string_list"} and target_type not in TEXT
            ):
                raise ValueError(f"目标字段「{name}」类型与方案声明不兼容")
            types[name] = (category, target_type, target_props[name].get("ignore_above"))
            if handling == "derived":
                continue
            if len(options) > 1:
                raise ValueError(f"来源字段「{name}」有多个匹配：{'、'.join(options)}")
            if not origin:
                if handling == "month":
                    continue
                raise ValueError(f"来源缺少字段「{name}」")
            source_type = _type_spec(source_props, origin)
            if category in {"date", "datetime"} and source_type not in DATES | TEXT or (
                category in {"number", "float", "integer"} and source_type not in NUMERIC | TEXT
            ) or category == "boolean" and source_type != "boolean":
                raise ValueError(f"来源字段「{origin}」与目标字段「{name}」的类型不兼容")
        except ValueError as exc:
            issues.append(str(exc))
    return fields, types, derive, issues


def _numeric_ranges(value, mapping: str):
    if value is None:
        return
    width = {"byte": 8, "short": 16, "integer": 32, "long": 64}.get(mapping)
    if width and (int(value) != value or not -(2**(width - 1)) <= value < 2**(width - 1)):
        raise ValueError("超过目标索引整数范围或不是整数")


def _row(hit, fields, types, derive, required, date_field, month_field, month, month_text, zone):
    supplied = hit["_source"]
    record = {}
    # Derive from the original business clock value, not from an already
    # normalized UTC representation. This matches the profile's derivation rules.
    for f in fields:
        if f.handling == "converted":
            record[f.target] = supplied.get(f.source)
        elif f.handling == "month" and f.source:
            value = supplied.get(f.source)
            if value not in (None, "") and _month(value) != month:
                raise ValueError(f"来源月份字段「{f.source}」包含跨月或无效记录")
    record[month_field] = month_text
    record = derive.apply(record, provided_only=True)
    # Guard the source/target clock month after applying the target's date rule.
    from terminator.analysis.portable.definition import input_datetime, instant, offset_minutes

    day_value = record.get(date_field)
    if not isinstance(day_value, str) or input_datetime(day_value)[:7] != month:
        raise ValueError(f"按目标日期字段「{date_field}」换算后混入跨月或无效记录")
    if _month(record.get(month_field)) != month:
        raise ValueError(f"派生月份字段「{month_field}」与所选月份不一致")
    # Use the same spelling as the target report's equality filter.
    record[month_field] = month_text
    for field, (category, mapping, limit) in types.items():
        try:
            record[field] = _coerce(record.get(field), category, zone)
            _numeric_ranges(record[field], mapping)
            values = record[field] if isinstance(record[field], list) else [record[field]]
            if isinstance(limit, int) and any(isinstance(v, str) and len(v) > limit for v in values):
                raise ValueError("文本长度超过目标索引可统计的限制")
            if field in required and record[field] in (None, "", []):
                raise ValueError("该字段不能为空")
        except (ValueError, ArithmeticError) as exc:
            raise ValueError(f"字段「{field}」存在无法安全转换的值：{exc}") from None
    stored = record[date_field]
    if types[date_field][0] == "date":
        stored_month = stored[:7] if stored else None
    else:
        stored_month = (instant(stored) + timedelta(minutes=offset_minutes(zone))).date().isoformat()[:7] if stored else None
    if stored_month != month:
        raise ValueError("日期转换后的索引月份与所选月份不一致")
    return record


def _review(es, source, target, month, data, *, include_months: bool = False) -> Plan:
    date_field = data.get("date_field") or "timestamp"
    month_field = data.get("month_field") or "data_month"
    zone = data.get("timezone") or "UTC"
    month_text = month.replace("-", "") if len(str(data.get("target_month") or "")) == 6 else month
    source_mapping = _exact_mapping(es, source)
    target_mapping = _exact_mapping(es, target)
    _index_settings(es, source)
    _index_settings(es, target, writing=True)
    if target_mapping.get("_routing", {}).get("required"):
        raise ValueError("目标需要自定义路由，不能安全追加")
    fields, types, rules, issues = _layout(data, source_mapping, target_mapping, date_field, month_field)
    base = ESMonthReview(source=source, target=target, month=month, targetMonths=[], moreTargetMonths=False,
                         fields=fields, issues=issues, rows=0, alreadyPresent=0, estimatedNew=0)
    if issues:
        return Plan(base, {}, [], None, None)
    raw_date = date_field
    while raw_date in rules.rules:
        raw_date = rules.rules[raw_date]["source"]
    origins = {f.target: f.source for f in fields if f.source}
    raw_date = origins.get(raw_date)
    partition = origins.get(month_field) or (month_field if month_field in source_mapping.get("properties", {}) else None)
    props = source_mapping.get("properties", {})
    range_field = raw_date if raw_date and props[raw_date]["type"] in DATES else None
    term_field = partition if partition and props[partition].get("type") in {"keyword", "constant_keyword"} else None
    v_source, v_target = _revision(es, source), _revision(es, target)
    target_zone = "UTC" if types[date_field][0] == "date" else zone
    target_query = _month_query(date_field, month_field, month, target_zone)
    documents = {}
    required = set(data.get("no_empty_fields") or ())
    size = 0
    projected = sorted(set(origins.values()) | ({term_field} if term_field else set()))
    try:
        if include_months:
            base.targetMonths, base.moreTargetMonths = _target_months(es, target, date_field, target_zone)
        for hit in _rows(es, source, _month_query(range_field, term_field, month, zone), projected):
            if term_field and (value := hit["_source"].get(term_field)) not in (None, "") and _month(value) != month:
                raise ValueError(f"来源月份字段「{term_field}」包含跨月或无效记录")
            doc_id = "dat-month-" + digest([v_source[0], hit["_id"], hit.get("_routing")])
            if doc_id in documents:
                raise ValueError("来源存在无法区分的文档标识")
            record = _row(hit, fields, types, rules, required, date_field, month_field, month, month_text, zone)
            size += len(json.dumps(record, ensure_ascii=False, allow_nan=False).encode())
            if size > MAX_BYTES:
                raise ValueError("转换后的数据超过 64 MiB，未写入")
            documents[doc_id] = record
        seen = set()
        for hit in _rows(es, target, target_query, True):
            doc_id = hit["_id"]
            if doc_id not in documents or hit.get("_source") != documents[doc_id]:
                raise ValueError("目标该月份已有非本次追加的记录；不会合并、覆盖或重复写入")
            seen.add(doc_id)
        if _revision(es, source) != v_source or _revision(es, target) != v_target:
            raise ValueError("索引在核对期间变动，请重新预检")
        if not documents:
            raise ValueError("来源没有此月份的可用记录")
    except (ValueError, ArithmeticError) as exc:
        base.issues.append(str(exc))
        return Plan(base, {}, [], v_target, v_source)
    missing = [key for key in documents if key not in seen]
    base.rows = len(documents)
    base.alreadyPresent = len(seen)
    base.estimatedNew = len(missing)
    base.review = digest([source, target, month, v_source[0], v_target[0], data,
                          sorted((key, digest(value)) for key, value in documents.items())])
    return Plan(base, documents, missing, v_target, v_source)


def _write(es, plan: Plan) -> ESMonthReceipt:
    review = plan.review
    index = review.target
    added = 0
    attempted = False
    try:
        if _revision(es, review.source) != plan.source_version or _revision(es, index) != plan.target_version:
            raise HTTPException(409, "索引刚发生变动，请重新预检")
        target_version = plan.target_version
        for start in range(0, len(plan.missing), 500):
            if start and (_revision(es, review.source) != plan.source_version or
                          _revision(es, index) != target_version):
                break
            payload: list[dict] = []
            chunk = plan.missing[start:start + 500]
            for key in chunk:
                payload.extend(({"create": {"_id": key}}, plan.documents[key]))
            attempted = True
            response = es.bulk(index=index, operations=payload, refresh="wait_for", pipeline="_none",
                               filter_path="items.*._index,items.*._id,items.*.status")
            items = response["items"]
            if len(items) != len(chunk):
                break
            for key, result in zip(chunk, items, strict=True):
                item = result["create"]
                if item["_index"] != index or item["_id"] != key:
                    raise ValueError("ES 写入回执与目标不一致")
                if item["status"] == 201:
                    added += 1
            if any(item["create"]["status"] != 201 for item in items):
                break
            current = _revision(es, index)
            if (current[0] != target_version[0] or current[2] - target_version[2] != len(chunk)
                    or current[1].keys() != target_version[1].keys()
                    or sum(current[1].values()) - sum(target_version[1].values()) != len(chunk)):
                break
            target_version = current
    except (ApiError, TransportError, KeyError, ValueError) as exc:
        log.warning("ES month append uncertain target=%s month=%s type=%s", index, review.month, type(exc).__name__)
    finally:
        if attempted:
            preview_cache.mark_es_import(index)
    # Full target verification happens in the route after the bulk response.
    return ESMonthReceipt(source=review.source, target=index, month=review.month, rows=review.rows,
                          added=added, verified=review.alreadyPresent,
                          status="uncertain" if attempted else "complete")


def es_month_append_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/profiles/{name}/es-month-append", tags=["ES month append"])

    def scope(name: str, selected: str | None = None):
        settings = get_settings()
        profile = operations.target_for(root, name)
        try:
            data = read_profile(str(profile))["data"]
            if local(data) or data.get("connected_read_only"):
                return None, settings, data
        except (ValueError, ProfileError) as exc:
            raise HTTPException(422, "不能核对当前方案的数据源") from exc
        source = settings.es_profile_bind_index
        target = data.get("es_index") or settings.es_index
        if not source or not INDEX.fullmatch(source) or not isinstance(target, str) or not INDEX.fullmatch(target) or source == target:
            return None, settings, data
        if selected is not None:
            bound_index(selected, source)
        return ESMonthSource(source=source, target=target), settings, data

    @router.get("/source", response_model=ESMonthSource | None)
    def es_month_source(name: str):
        return scope(name)[0]

    def prepare(name, selection):
        authorized, settings, data = scope(name, selection.source)
        if authorized is None:
            raise HTTPException(403, "没有已授权的独立来源或当前方案不可写")
        try:
            _bounds(selection.month)
        except ValueError:
            raise HTTPException(422, "所选月份超出可用日期范围") from None
        return authorized, settings, data

    @router.post("/review", response_model=ESMonthReview)
    def review_es_month_append(name: str, selection: ESMonthSelection):
        authorized, settings, data = prepare(name, selection)
        try:
            with create_es_client(settings) as es:
                return _review(es, authorized.source, authorized.target, selection.month, data,
                               include_months=True).review
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except (ApiError, TransportError, IncompleteSearch) as exc:
            log.warning("ES month review failed profile=%s type=%s", name, type(exc).__name__)
            raise HTTPException(503, "暂不能核对来源和目标索引，未写入") from None

    @router.post("/commit", response_model=ESMonthReceipt)
    def commit_es_month_append(name: str, selection: ESMonthCommit):
        authorized, settings, data = prepare(name, selection)
        try:
            with create_es_client(settings) as es:
                plan = _review(es, authorized.source, authorized.target, selection.month, data)
                if plan.review.review != selection.review:
                    message = "；".join(plan.review.issues[:2]) or "预检内容已变化，请重新预检"
                    raise HTTPException(409, message)
                receipt = _write(es, plan)
                if receipt.status == "uncertain":
                    try:
                        after = _review(es, authorized.source, authorized.target, selection.month, data)
                        if after.review.review == selection.review:
                            receipt.verified = after.review.alreadyPresent
                            receipt.status = "incomplete" if after.missing else "complete"
                    except (ValueError, ApiError, TransportError, IncompleteSearch) as exc:
                        log.warning("ES month write verification failed profile=%s type=%s", name, type(exc).__name__)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except (ApiError, TransportError, IncompleteSearch) as exc:
            log.warning("ES month commit preflight failed profile=%s type=%s", name, type(exc).__name__)
            raise HTTPException(503, "写入前无法核对索引，请重新预检") from None
        log.info("ES month append profile=%s source=%s target=%s month=%s rows=%d added=%d verified=%d status=%s",
                 name, receipt.source, receipt.target, receipt.month, receipt.rows, receipt.added,
                 receipt.verified, receipt.status)
        return receipt

    return router
