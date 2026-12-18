"""Plan and verify a new profile binding without altering either source."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from elasticsearch import ApiError, TransportError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from terminator.analysis.metrics._llm_usage import metric_uses_llm
from terminator.analysis.metrics._query_plan import build_metric_definitions, order_metric_dependencies
from terminator.analysis.metrics._registry import metric_module
from terminator.analysis.portable.definition import offset_minutes
from terminator.analysis.portable.query import primary_query
from terminator.analysis.portable.runtime import execution_kind, local_adapter_plan, local_support
from terminator.api import operations
from terminator.api.metric_plan import validate_metric_plan
from terminator.api.migration_candidate import MigrationCandidates, valid_prefix, verify_migration_source
from terminator.api.migration_rows import check_local_dates, validate_mapping
from terminator.config.profile import metric_requirements_from_profile, read_profile, report_spec_from_profile
from terminator.config.schema import MetricDefinition
from terminator.config.settings import get_settings
from terminator.data import dataset
from terminator.data.es_client import create_es_client
from terminator.data.revisions import index_revision
from terminator.data.source import engine_of

Engine = Literal["duckdb", "elasticsearch"]
Status = Literal["ready", "review", "blocked"]
Mode = Literal["copy", "bind"]
_COMMON = {"keyword", "string", "integer", "date", "datetime", "boolean", "number", "float"}
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z", re.ASCII)
_INDEX = re.compile(r"[a-z0-9][a-z0-9_.-]{0,254}\Z", re.ASCII)
_MAX_ROWS = 100_000


class MigrationCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Mode = "copy"
    target: str | None = Field(default=None, min_length=1, max_length=128)


class MigrationFinding(BaseModel):
    key: str
    status: Status
    text: str


class MigrationCheck(BaseModel):
    source: str
    sourceEngine: Engine
    targetEngine: Engine
    mode: Mode
    data: str
    canVerify: bool
    token: str | None = None
    findings: list[MigrationFinding]


class CandidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    token: str = Field(pattern=r"^[a-f0-9]{32}$")


class PrepareRequest(CandidateRequest):
    targetName: str = Field(min_length=2, max_length=49)


class InterruptedCandidate(BaseModel):
    token: str
    candidate: str
    phase: Literal["staging", "ready", "activating"]


class CandidateResponse(BaseModel):
    status: Literal["planned", "running", "ready", "enabled", "cancelled", "failed"]
    candidate: str | None
    summary: dict
    error: str | None


def declared_schema(data: dict) -> dict[str, str]:
    fields, required = data.get("field_types"), data.get("required_fields")
    if not isinstance(fields, dict) or not isinstance(required, list) or not required:
        return {}
    if any(not isinstance(name, str) or not _FIELD.fullmatch(name)
           or not isinstance(fields.get(name), str) or fields[name] not in _COMMON for name in required):
        return {}
    return {name: fields[name] for name in required}


def monthly_date_field(definition: MetricDefinition, data: dict) -> str:
    """A narrow migration eligibility check; the runtime adapter defines the plan."""
    params = definition.params
    field = params.get("field")
    if params.get("calendar_interval") not in ("month", "1M"):
        raise ValueError("旧日期直方图目前只预检明确的月分桶；其他粒度尚不能迁移")
    if not isinstance(field, str) or field != data.get("date_field") or declared_schema(data).get(field) != "date":
        raise ValueError("月分桶需要方案的纯日期字段，不能转换时间戳或未选中的字段")
    if data.get("row_filters") or data.get("target_month"):
        raise ValueError("旧月分桶含行级或目标月限制，不能为了迁移扩大范围")
    if definition.inputs or params.get("scope") not in (None, "all", "current") or (
        set(params) - {"field", "calendar_interval", "scope", "title", "label", "aliases"}
    ):
        raise ValueError("旧月分桶不能带原生筛选、自定义分桶参数或上游绑定")
    plan = local_adapter_plan(definition, {"data_profile": data})
    if plan is None or field not in plan.fields:
        raise ValueError("无法用现有双引擎月度计划核对")
    return field


def check_layout(cfg: dict, engine: Engine, *, exact_dates: set[str] | None = None) -> list[MigrationFinding]:
    output: list[MigrationFinding] = []

    def add(key: str, status: Status, text: str):
        output.append(MigrationFinding(key=key, status=status, text=text))

    data = cfg["data"]
    fields = data.get("field_types") or {}
    required = data.get("required_fields") or []
    if not declared_schema(data):
        add("schema", "blocked", "迁移需要有明确类型的顶层标量字段；复杂映射、列表及未声明字段不自动转换。")
    else:
        add("schema", "ready", f"检查 {len(required)} 个已声明字段；写入前还需核类型与精度，不猜测转换。")
    try:
        offset_minutes(data.get("timezone") or "UTC")
        primary_query({"data_profile": data})
        add("scope", "ready", "仅使用原方案保存的行级范围和目标月份；保留条件，不读范围外的记录。")
    except (ValueError, TypeError):
        add("scope", "blocked", "时间或行级范围不能由共用查询核对，不能迁移。")

    keys = data.get("identity_fields") or []
    if not keys or not set(keys) <= set(required) or any(fields.get(k) not in {"keyword", "string", "integer"} for k in keys):
        add("key", "blocked", "需要已声明、可精确对账的记录标识（文本关键词或整数），不会猜主键。")
    else:
        add("key", "ready", "保留已声明的记录标识；执行时需逐行核对缺失、重复、前导零及空值。")

    metrics = (cfg.get("metrics") or {}).get("metrics") or []
    try:
        report_spec_from_profile(cfg)
        needed = metric_requirements_from_profile(cfg).ids
        definitions = build_metric_definitions(metrics)
        ordered = order_metric_dependencies(needed, definitions)
        missing = set(needed) - definitions.keys()
        if missing:
            raise ValueError("有报告输出引用缺失指标")
        chosen = [item for item in metrics if item["id"] in ordered]
        plan = validate_metric_plan(chosen, required, fields)
        if not plan["ok"]:
            add("metric-plan", "blocked", "有字段、上游或指标结果契约未通过检查，请先在指标编辑中核对。")
        definitions_json = {m["id"]: m for m in chosen}
        if not ordered:
            add("metric-plan", "blocked", "没有可对账的指标；不会启用空报告候选。")
        for mid in ordered:
            definition = definitions[mid]
            module = metric_module(definition.module)
            try:
                if metric_uses_llm(definitions_json[mid]):
                    raise ValueError("此指标需要调用模型，迁移不会用两份跳过模型的结果代替实际对账")
                if engine == "duckdb":
                    local_support(definition.module, definitions_json[mid].get("inputs"), module)
                # Only execution already shared by both engines can count here;
                # admission on one side alone is not semantic equivalence (#665).
                kind = execution_kind(definition.module, module)
                if getattr(module, "DIRECT_LOCAL_ACCESS", False):
                    raise ValueError("当前只具备一个引擎的可验证执行路径")
                if kind == "elasticsearch":
                    if definition.module != "date_histogram":
                        raise ValueError("当前只具备一个引擎的可验证执行路径")
                    date_field = monthly_date_field(definition, data)
                    if exact_dates is not None:
                        exact_dates.add(date_field)
                    add("metric:" + mid, "review", f"{mid}：仅核对同一纯日期 UTC 月分桶；仍须两端实际成品和数值一致。")
                if definition.module == "archive_rollforward_series":
                    raise ValueError("历史拼接需要原报告的可信交接，当前不能自动复制")
                if any((m.get("scope") == "all") for m in chosen if m["id"] == mid) and data.get("target_month"):
                    raise ValueError("跨月指标需要当前目标月份以外的数据，迁移不会扩大范围")
            except ValueError as exc:
                add("metric:"+mid, "blocked", f"{mid} / {definition.module}：{exc}")
        if chosen and not any(f.key.startswith("metric") and f.status == "blocked" for f in output):
            add("metrics", "ready", f"{len(chosen)} 个输出及上游指标可用现有共用路径；仍需两端核对实际成品和数值。")
    except (KeyError, ValueError, TypeError, AttributeError):
        add("metric-plan", "blocked", "报告、台账或上游引用不能完整验证，不自动换成其它指标。")

    render = cfg.get("render") or {}
    linked = any(data.get(key) for key in ("auxiliary", "lookup_sources", "dataset_links", "linked_sources",
                                              "derived_fields", "cleaning", "source_cleaning", "corrections", "_corrections"))
    if linked or any((m.get("module") in {"lookup_reconcile", "source_cleaning", "latest_key_rows"}
                      for m in metrics if isinstance(m, dict))):
        add("links", "blocked", "方案含清洗、关联字典或辅助数据依赖；不能假定资源可迁移，原链接保持不变。")
    if data.get("history_origin") or (cfg.get("narrative") or {}).get("chapters"):
        add("narrative", "blocked", "方案引用历史或自定义叙事；不能将未复制的内容作为等价候选。")
    if any((spec or {}).get("template") for spec in (render.get("docx"), render.get("theme")) if isinstance(spec, dict)):
        add("assets", "blocked", "成品使用自定义模板文件，不能只复制报告配置后声称等价。")
    return output


def inspect_source(path: Path, cfg: dict, schema: dict[str, str], exact_dates: tuple[str, ...] = ()) -> tuple[str, int]:
    data = cfg["data"]
    if engine_of(data) == "duckdb":
        snap = dataset.current(path, data)
        check_local_dates(snap, exact_dates)
        if snap.rows > _MAX_ROWS:
            raise ValueError("此版本超过本入口核对的 100,000 行上限")
        return f"本地文件 v{snap.version}", snap.rows
    settings = get_settings()
    name = data.get("es_index") or settings.es_index
    if not _INDEX.fullmatch(name):
        raise ValueError("需要具体 ES 索引，不能迁移字符串模式、别名或多个索引")
    try:
        with create_es_client(settings) as es:
            verify_migration_source(data, es)
            check = index_revision(es, name)
            if not check:
                raise ValueError("无法核对索引权限、完整分片或版本；未读取或复制数据")
            if check[2] > _MAX_ROWS:
                raise ValueError("该索引超过本入口核对的 100,000 行上限")
            if schema:
                validate_mapping(es.options(request_timeout=3, max_retries=0), name, schema, exact_dates=exact_dates)
    except (ApiError, TransportError):
        raise ValueError("无法核对实际索引映射或权限；未读取或复制数据") from None
    return f"Elasticsearch · {name}", check[2]


def profile_migration_router(root: Path, operation_version) -> APIRouter:
    candidates = MigrationCandidates(root, operation_version)
    router = APIRouter(prefix="/api/profile-migration", tags=["profile migration"])

    @router.post("/{name}/check")
    def check(name: str, request: MigrationCheckRequest) -> MigrationCheck:
        if name.startswith("."):
            raise HTTPException(404, "未找到可用方案")
        path = operations.target_for(root, name)
        try:
            cfg = read_profile(str(path))
            source_engine = engine_of(cfg["data"])
        except (KeyError, ValueError, OSError) as exc:
            raise HTTPException(400, "无法读取来源方案或授权范围") from exc
        engine = "elasticsearch" if source_engine == "duckdb" else "duckdb"
        schema = declared_schema(cfg["data"])
        monthly_fields: set[str] = set()
        findings = check_layout(cfg, engine, exact_dates=monthly_fields)
        exact_dates = tuple(sorted(monthly_fields))
        from terminator.business_rules import rule_revision
        from terminator.data.link_sources import auxiliary_current

        if rule_revision(path):
            findings.append(MigrationFinding(key="business-rules", status="blocked",
                text="此方案有已保存业务规则，并非普通报告配置；未核对规则与历史版本的等价性，不复制。"))
        if source_engine == "duckdb" and auxiliary_current(path, cfg["data"]):
            findings.append(MigrationFinding(key="auxiliary", status="blocked",
                text="来源还连有辅助数据集，迁移不能意外扩大或丢失其范围。"))
        source_label = ""
        dest_path = dest = None
        try:
            source_label, _ = inspect_source(path, cfg, schema, exact_dates)
            physical = f"及 {len(schema)} 个已声明字段的实际映射" if source_engine == "elasticsearch" and schema else ""
            findings.append(MigrationFinding(key="source",status="ready",
                text=f"已核对来源版本{physical}。实际迁移时才核对已授权范围内的有效记录。"))
        except ValueError as exc:
            findings.append(MigrationFinding(key="source",status="blocked",text=str(exc)))
        if request.mode == "bind":
            if not request.target or request.target == name or request.target.startswith("."):
                findings.append(MigrationFinding(key="target",status="blocked",text="请选一个不同的、已存在的目标方案。"))
            else:
                dest_path=operations.target_for(root, request.target)
                try:
                    dest=read_profile(str(dest_path))
                    if engine_of(dest["data"]) != engine:
                        raise ValueError("目标未使用另一个数据引擎")
                    # An independently configured target may be narrowed, never
                    # relaxed to the source scheme merely in order to compare.
                    auth = ("row_filters", "timezone", "target_month", "month_field", "date_field")
                    if any(cfg["data"].get(k) != dest["data"].get(k) for k in auth):
                        raise ValueError("两端行级限制、月份或时区不一致；不重新绑定扩大范围")
                    if engine == "elasticsearch" and dest["data"].get("es_index") != get_settings().es_profile_bind_index:
                        raise ValueError("目标不在部署显式允许的只读连接范围")
                    label, _ = inspect_source(dest_path, dest, schema, exact_dates)
                    findings.append(MigrationFinding(key="target",status="review",
                        text=f"已核实目标 {label}。重新绑定不复制也不写原数据，仍需实际对账后才能启用。"))
                except (ValueError, KeyError):
                    findings.append(MigrationFinding(key="target",status="blocked",
                        text="目标类型、授权、版本、已保存范围或实际字段映射不匹配，不能复用。"))
        elif engine == "elasticsearch" and not valid_prefix(get_settings().es_profile_migration_prefix):
            findings.append(MigrationFinding(key="target",status="blocked",
                text="部署未配置专用迁移索引范围，不会向任何现有索引写入。"))
        else:
            findings.append(MigrationFinding(key="target",status="review",
                text="复制必须在独立候选创建，不覆盖当前方案、数据或成品。"))
        token=None
        if not any(item.status == "blocked" for item in findings):
            try:
                token=candidates.plan(path,cfg,engine,request.mode,dest_path,dest,exact_dates=exact_dates)
            except ValueError as exc:
                findings.append(MigrationFinding(key="proof",status="blocked",text=str(exc)))
        return MigrationCheck(source=name,sourceEngine=source_engine,targetEngine=engine,mode=request.mode,data=source_label,
                              canVerify=token is not None,token=token,findings=findings)

    def run(action, name, token, *args):
        try:
            return action(name,token,*args)
        except (ValueError, FileExistsError) as exc:
            raise HTTPException(409,str(exc) if isinstance(exc,ValueError) else "候选名称已经被使用，未覆盖") from None

    @router.get("/{name}/recoverable")
    def recoverable(name: str) -> list[InterruptedCandidate]:
        operations.target_for(root, name)
        return [InterruptedCandidate(**item) for item in candidates.recoverable(name)]

    @router.post("/{name}/prepare")
    def prepare(name: str, request: PrepareRequest) -> CandidateResponse:
        return CandidateResponse(**run(candidates.prepare,name,request.token,request.targetName))

    @router.post("/{name}/status")
    def status(name: str, request: CandidateRequest) -> CandidateResponse:
        return CandidateResponse(**run(candidates.current,name,request.token))

    @router.post("/{name}/activate")
    def activate(name: str, request: CandidateRequest) -> CandidateResponse:
        return CandidateResponse(**run(candidates.activate,name,request.token))

    @router.post("/{name}/discard")
    def discard(name: str, request: CandidateRequest) -> CandidateResponse:
        return CandidateResponse(**run(candidates.discard,name,request.token))

    return router
