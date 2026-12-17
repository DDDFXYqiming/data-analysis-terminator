"""FastAPI 薄壳应用。

设计原则：
1. 只做桥接与序列化，不改动 CLI 既有行为。
2. 所有业务计算仍走 terminator 原有链路。
3. ES 不通时返回 mock，让前端在没有数据环境时也能开发。
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO, Literal

import httpx
from fastapi import FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from terminator.api.table_details import DetailRequest, TableDetails
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from terminator import __version__
from terminator import chat_history as chat_store
from terminator.analysis.metrics._registry import UNIVERSAL_PARAMS, metric_module
from terminator.api.editor_recovery import recovery_router
from terminator.progress import PreviewCancelled
from terminator.api import mock_data, model_service, modules, operations, preview_cache, preview_progress, profiles_io, trial_context, yaml_io
from terminator.api import response_types as responses
from terminator.api.request_log import RequestLogMiddleware, RequestTrace, safe_token
from terminator.analysis.portable import AnalysisSpec, Measure
from terminator.analysis.portable.query import bind
from terminator.analysis.portable.runtime import local_support
from terminator.api.analysis_setup import AnalysisSetup, source_info, starter, validate_binding
from terminator.api.backup import BackupDownload, export_index
from terminator.data import dataset
from terminator.data.source import engine_of, has_analysis, local, requires_real
from terminator.api.field_impact import describe_impact
from terminator.api.file_check import SUPPORTED_FORMATS
from terminator.api.fields_io import FieldsConflict, write_fields
from terminator.api.group_field import GroupConflict, change_group_field, group_fields, semantic_fields
from terminator.api.import_archive import UPLOAD_MIB, Archive, read_archive
from terminator.api.workbook_preview import WorkbookPreview, preview_workbook
from terminator.config import settings as runtime_settings
from terminator.config.profile import (
    ProfileError,
    _find_config_file,
    clear_profile_caches,
    load_metric_requirements,
    load_profile,
    load_report_spec,
    read_profile,
    read_profile_listing,
)
from terminator.data.field_pool import PoolFieldType, selected_fields
from terminator.data.field_pool import check_field_names as _check_field_names
from terminator.logger import get_logger, setup_logger

REPO_ROOT = Path(__file__).resolve().parents[3]
PROFILES_DIR = REPO_ROOT / "profiles"
LOG_DIR = REPO_ROOT / "logs"


IMPORT_LIMIT_MIB = 100


def _check_import_file(file: UploadFile) -> tuple[str, str]:
    shown = (file.filename or "").strip()
    lowered = shown.lower()
    if not lowered.endswith(SUPPORTED_FORMATS):
        raise HTTPException(400, "请选择 Excel、UTF-8 CSV 或 ZIP 文件")
    size = file.file.seek(0, os.SEEK_END)
    file.file.seek(0)
    if not size:
        raise HTTPException(400, "文件是空的")
    limit = UPLOAD_MIB if lowered.endswith(".zip") else IMPORT_LIMIT_MIB
    if size > limit * 1024 * 1024:
        raise HTTPException(400, f"文件超过 {limit} MiB，请先在本地拆分")
    return shown, lowered


def _read_header_and_rows(
    source: BinaryIO, lowered_name: str, sample: int = 5
) -> tuple[list[str], list[list[str]], list[str], str | None]:
    import pandas as pd

    rows: list[list[str]] = []
    sheet_names: list[str] = []
    active_sheet: str | None = None

    if lowered_name.endswith(".csv"):
        stream = io.TextIOWrapper(source, encoding="utf-8-sig", newline="")
        try:
            reader = csv.reader(stream, strict=True)
            headers = next(reader, [])
            if sample:
                rows = [row or [""] * len(headers) for row in islice(reader, sample)]
        finally:
            stream.detach()
    else:
        with pd.ExcelFile(source) as book:
            sheet_names = [str(n) for n in book.sheet_names]
            active_sheet = sheet_names[0] if sheet_names else None
            frame = book.parse(
                0, header=None, nrows=(sample + 1) if sample else 1, dtype=object, keep_default_na=False
            )
        if not len(frame):
            return [], [], sheet_names, active_sheet
        headers = ["" if pd.isna(v) else str(v) for v in frame.iloc[0]]
        if sample:
            rows = [
                ["" if pd.isna(v) else str(v) for v in frame.iloc[i]]
                for i in range(1, min(len(frame), sample + 1))
            ]

    if not headers:
        raise ValueError("没有可用表头")
    return headers, rows, sheet_names, active_sheet


def _backfill_field_pool(target: Path, headers: list[str], mapping: dict[str, str],
                         sample_rows: list[list[str]]) -> list[str]:
    from terminator.api.header_map import guess_type
    from terminator.api.profiles_io import write_profile
    from terminator.config.profile import clear_profile_caches, read_profile

    try:
        cfg = read_profile(str(target))
    except ProfileError:
        return []
    data = {k: v for k, v in (cfg.get("data") or {}).items() if not str(k).startswith("_")}
    if data.get("field_types"):
        return []

    names: list[str] = []
    types: dict[str, str] = {}
    aliases: dict[str, str] = dict(data.get("field_aliases") or {})
    for index, header in enumerate(headers):
        if not str(header).strip():
            continue
        name = str(mapping.get(header) or header).strip()
        if not name or name in types:
            continue
        values = [str(row[index]) if index < len(row) else "" for row in sample_rows]
        guess = guess_type(values)
        kind = {"datetime": "datetime", "number": "number"}.get(guess, "string")
        names.append(name)
        types[name] = kind
        aliases[str(header)] = name
    if not names:
        return []

    data["adapter"] = "field_pool"
    data["required_fields"] = names
    data["field_types"] = types
    data["field_roles"] = {
        name: ("calculate" if types[name] == "number" else "display") for name in names
    }
    data["field_aliases"] = aliases
    try:
        write_profile(target, {"data": data})
    except ValueError:
        return []
    clear_profile_caches()
    return names


def _import_roots() -> list[Path]:
    roots = [REPO_ROOT / "import"]
    extra = os.environ.get("TERMINATOR_IMPORT_ROOTS", "")
    for item in extra.split(os.pathsep):
        item = item.strip()
        if item:
            roots.append(Path(item).expanduser())
    return roots

setup_logger(log_dir=str(LOG_DIR), log_prefix="api")
logger = get_logger("terminator.api")
logging.getLogger("uvicorn.access").disabled = True

_execd = ThreadPoolExecutor(max_workers=2, thread_name_prefix="report-job")
_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()

_PROFILE_CONFIG_PARTS = ("data", "metrics", "report", "render", "narrative")


def _profile_config_snapshot(profile_path: str) -> dict[str, tuple[str, int, int, str]]:
    root = Path(profile_path)
    snapshot: dict[str, tuple[str, int, int, str]] = {}
    for part in _PROFILE_CONFIG_PARTS:
        path = _find_config_file(root, part)
        if path is None:
            continue
        stat = path.stat()
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        snapshot[part] = (path.name, stat.st_mtime_ns, stat.st_size, digest)
        if part == "data" and b"dataset_id" in raw:
            from terminator.config.profile import _load_config_file

            data = _load_config_file(path)
            if local(data):
                active = dataset.versions(root, data)
                if active:
                    v = active[0]
                    snapshot["dataset"] = (v.dataset, v.version, v.rows, v.path.name)
                from terminator.data.link_sources import auxiliary_current

                auxiliary = auxiliary_current(root, data)
                if auxiliary:
                    snapshot["auxiliary"] = (auxiliary.dataset, auxiliary.version, auxiliary.rows, auxiliary.path.name)
    return snapshot


def _operation_version(target: Path) -> str:
    live = runtime_settings.get_settings()
    return operations.digest([target.name, _profile_config_snapshot(str(target)),
                              live.model_dump(mode="json")])


def _report_timing_scope(target: Path, start: str | None = None, end: str | None = None,
                         snapshot: dict | None = None) -> str:
    from terminator.report_timing import service_origin, timing_scope

    settings = runtime_settings.get_settings()
    runtime = (service_origin(settings.es_url), settings.es_index, service_origin(settings.llm_base_url), settings.llm_model,
               settings.llm_protocol, settings.llm_reasoning_effort, settings.llm_disable_thinking,
               settings.llm_stream, settings.llm_timeout_seconds)
    return timing_scope(target.name, snapshot if snapshot is not None else _profile_config_snapshot(str(target)),
                        start, end, runtime)


def _preview_versions(target: Path, data: dict[str, Any]) -> tuple[str, str]:
    snapshot = _profile_config_snapshot(str(target))
    settings = runtime_settings.get_settings()
    runtime = settings.model_dump(mode="json")
    source = None if local(data) else preview_cache.es_revision(data.get("es_index") or settings.es_index)
    requirements = load_metric_requirements(str(target))
    revision = operations.digest([target.name, snapshot, runtime])
    # Match the actual inputs to analyze(); output formatting is not an analysis input.
    inputs = [snapshot.get(part) for part in ("data", "metrics", "dataset", "auxiliary")]
    analysis = operations.digest([target.name, inputs, runtime, source, requirements.ids, requirements.by_chapter])
    return (revision if source is None else operations.digest([revision, source])), analysis


def _job_staleness(job: dict[str, Any]) -> tuple[bool, str | None]:
    if job.get("status") != "done":
        return False, None

    missing = [
        str(item.get("name") or "")
        for item in job.get("outputs") or []
        if not Path(str(item.get("path") or "")).is_file()
    ]
    if missing:
        names = "、".join(n for n in missing if n)
        return True, f"产物文件已不在磁盘上：{names}"

    stamp = job.get("configStamp")
    if isinstance(stamp, dict):
        current = _profile_config_snapshot(
            str(PROFILES_DIR / str(job.get("profile") or ""))
        )
        changed = sorted(
            part
            for part in set(stamp) | set(current)
            if stamp.get(part) != current.get(part)
        )
        if "dataset" in changed:
            return True, "本地数据已更新，请重新生成报告"
        if changed:
            names = "、".join(changed)
            return True, f"生成后 profile 配置改过（{names}），成品可能不是当前配置的结果"
    return False, None


def _describe_failure(exc: BaseException) -> str:
    text = str(exc)
    low = text.lower()

    metric = None
    m = re.search(r"Metric (\S+) failed", text)
    if m:
        metric = m.group(1)

    field = None
    fm = re.search(r"Fielddata is disabled on \[([^\]]+)\]", text)
    if fm:
        field = fm.group(1)
    else:
        nf = re.search(
            r"Field \[([^\]]+)\] of type \[text\] is not supported for aggregation",
            text,
        )
        if nf:
            field = nf.group(1)

    if field:
        where = f"指标 {metric} 的聚合" if metric else "聚合"
        return (
            f"{where}用到了字段 `{field}`，但它在 ES 里是 text 类型，不能直接聚合。"
            f"优先看它有没有 `.keyword` 子字段（映射里形如 "
            f"`{field}.keyword`），有就指向它；没有就把映射改成 keyword，"
            f"或给该字段加 fielddata=true（代价是堆内存）。"
        )

    im = re.search(r"no such index \[([^\]]+)\]", text)
    if im:
        return (
            f"ES 里没有索引 `{im.group(1)}` —— profile 配的索引名和数据源实际有的不一致。"
        )

    if (
        "connectionerror" in low
        or "connection error" in low
        or "newconnectionerror" in low
        or "connection refused" in low
        or "failed to establish" in low
        or "10061" in text
        or "max retries exceeded" in low
    ):
        return "连不上 Elasticsearch，无法取真实数据。"

    if "timeout" in low or "timed out" in low:
        return "Elasticsearch 查询超时（连接是通的，是这次查询太慢）。"

    if "shard" in low and ("lost" in low or "fail" in low):
        return (
            "Elasticsearch 分片在执行这次聚合时失败了（ES 本身是可连的，"
            "多半是某个分片的查询出错或超时）。可以缩小查询范围或稍后重试。"
        )

    if len(text) > 300:
        text = text[:300] + "…"
    return f"{type(exc).__name__}: {text}"


class PreviewRequest(BaseModel):
    profile: str = "mock_library"
    metric: dict[str, Any] = Field(default_factory=dict)
    allowLLM: StrictBool = False
    trialFor: str | None = Field(None, min_length=1, max_length=120)
    scopeRevision: str | None = Field(None, description="确认时回传首次响应的 scope.revision，防止执行范围变化")


class ReportRunRequest(BaseModel):
    profile: str = "mock_library"
    startDate: str | None = None
    endDate: str | None = None


class PoolField(BaseModel):
    name: str
    type: PoolFieldType
    role: Literal["display", "calculate"] = "display"
    alias: str | None = None


class ProfileCreateRequest(BaseModel):
    """以字段池、完整设计方案或已有方案为来源创建方案。复制时不接受新的设计。"""

    model_config = {"extra": "forbid"}

    name: str = Field(..., description="新 profile 名")
    from_: str | None = Field(None, alias="from", description="复制来源 profile 名")
    title: str | None = Field(None, description="报告标题，留空用名字")
    fields: list[PoolField] | None = Field(None, min_length=1)
    engine: Literal["duckdb", "elasticsearch"] | None = None
    analysis: AnalysisSetup | None = None
    group_field: str | None = None
    metrics: list[dict[str, Any]] | None = Field(
        None, description="指标设计；给了就不再用字段池自动推导"
    )
    chapters: list[dict[str, Any]] | None = Field(
        None, description="章节结构（每节带 renderer 与显式 metrics）"
    )
    sections: dict[str, Any] | None = Field(
        None, description="小节内容块，键是小节 id"
    )


ScalarParam = str | int | float | bool


class TimeCategory(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    type: Literal["terms"]
    field: str = Field(min_length=1)
    size: int = Field(default=20, ge=1, le=1000)


class MetricCreateRequest(BaseModel):
    model_config = {"extra": "forbid", "strict": True, "allow_inf_nan": False}

    id: str = Field(pattern=r"^[a-z_][a-z0-9_-]{1,48}$")
    module: str
    params: dict[str, ScalarParam | list[ScalarParam] | TimeCategory] = Field(default_factory=dict)
    analysis: AnalysisSpec | None = None
    inputs: dict[str, str] = Field(default_factory=dict)
    expected_cleaning: str | None = Field(None, max_length=48_000)


def _append_metric(
    target: Path, req: MetricCreateRequest,
) -> tuple[list[str], tuple[str, int, int, str], tuple[str, int, int, str]]:
    if modules.module_schema(req.module) is None:
        raise ValueError(f"未知模块：{req.module}")
    allowed = set(getattr(metric_module(req.module), "PARAM_KEYS", ())) | set(UNIVERSAL_PARAMS)
    if req.module == "aggregate":
        if req.params or req.analysis is None:
            raise ValueError("通用聚合请用 analysis 提交统计定义，不能混用旧参数")
    elif req.analysis is not None:
        raise ValueError("只有通用聚合模块接受 analysis 定义")
    if req.inputs and req.module not in {"result_projection", "rank_movement", "metric_formula"}:
        raise ValueError("此新增指标表单不支持绑定上游")
    unknown = req.params.keys() - allowed
    if unknown:
        raise ValueError(f"含未声明参数：{', '.join(sorted(unknown))}")
    if "field" in allowed and not str(req.params.get("field") or "").strip():
        raise ValueError("field 必填：请从字段池选择聚合字段")

    with TemporaryDirectory(dir=target) as temp:
        stage = Path(temp)
        original = stage / "original"
        original.mkdir()
        parts = ("data", "metrics", "report", "render")
        for part in parts:
            path = _find_config_file(target, part)
            if path is not None:
                if path.resolve() != path or not path.is_file():
                    raise ValueError(f"配置文件不是普通文件：{part}")
                shutil.copy2(path, original / path.name)
        cfg = read_profile(str(original))
        if req.module == "subcategory_regions":
            if cfg["data"].get("row_filters"):
                raise ValueError("当前方案含行级限制，二级分类的地区分布暂不支持；未保存指标")
            if not isinstance(req.params.get("province_field"), str) or not req.params["province_field"].strip():
                raise ValueError("请选择省份或地区字段")
            for key in ("size", "province_size", "top_n"):
                if key in req.params and (type(req.params[key]) is not int or req.params[key] < 1):
                    raise ValueError(f"{key} 必须是正整数")
        metrics = cfg["metrics"]["metrics"]
        existing = next((m for m in metrics if m.get("id")==req.id),None)
        if req.expected_cleaning is not None and req.module!="source_cleaning":
            raise ValueError("这个入口只支持编辑本地清洗规则")
        if existing is not None and req.expected_cleaning is None:
            raise HTTPException(409, f"指标 id 已存在：{req.id}")
        try:
            pool = selected_fields(cfg["data"])
        except ValueError:
            pool = []
        params = dict(req.params)
        for key, value in req.params.items():
            category = req.module == "date_histogram_nested" and key == "sub_agg"
            if isinstance(value, TimeCategory):
                if not category:
                    raise ValueError("仅时间嵌套统计的 sub_agg 支持分类对象")
                if value.field not in pool:
                    raise ValueError("sub_agg.field 必须来自当前字段池")
                params[key] = value.model_dump()
            elif category:
                raise ValueError("sub_agg 请使用包含 type、field、size 的分类对象")
            if pool and key.endswith("field"):
                if any(v not in pool for v in (value if isinstance(value, list) else [value])):
                    raise ValueError(f"{key} 必须来自当前字段池")
        if local(cfg["data"]):
            local_support(req.module, req.inputs, metric_module(req.module))
        if req.analysis is not None:
            try:
                bind(req.analysis, {"data_profile": cfg["data"]})
            except ValueError as exc:
                raise ValueError(f"指标 {req.id}：{exc}") from exc
            params = req.analysis.model_dump(exclude_none=True)
        definition = {"id": req.id, "module": req.module, **params}
        if req.module in {"result_projection", "rank_movement", "metric_formula"}:
            from terminator.analysis.metrics.result_contract import validate_links

            definition["inputs"] = req.inputs
            validate_links([definition], {m["id"]: m for m in metrics})
            plan = modules.preview_plan(target.name, definition, profiles_dir=target.parent, profile_config=cfg)
            plan.require_complete()
            if plan.llm_ids:
                raise ValueError("此组合入口仅支持可直接核对的非模型结果")
        if req.module in {"row_formula", "case_calculation"}:
            from terminator.analysis.metrics.standalone.formulas import prepare

            prepare(req.module,params,{"data_profile":cfg["data"]})
        if req.module=="source_cleaning":
            from terminator.api.cleaning_edit import prepare_cleaning_change
            if not local(cfg["data"]):
                raise ValueError("清洗规则只支持本地 DuckDB 方案")
            prepare_cleaning_change(existing,metrics,cfg.get("render") or {},definition,req.expected_cleaning)
        if existing is None:
            metrics.append(definition)
        else:
            metrics[metrics.index(existing)]=definition
        source = _find_config_file(original, "metrics")
        if source is None:
            raise ValueError("这个方案没有指标配置，无法新增指标")
        prior = source.read_bytes()
        original_stamp = (source.name, source.stat().st_mtime_ns, len(prior), hashlib.sha256(prior).hexdigest())
        shutil.copy2(source, stage / source.name)
        written = profiles_io.write_profile(stage, {"metrics": cfg["metrics"]})
        staged = stage / source.name
        updated = staged.read_bytes()
        stat = staged.stat()
        metric_stamp = (source.name, stat.st_mtime_ns, len(updated), hashlib.sha256(updated).hexdigest())

        def check_parts(committed: bool) -> None:
            for part in parts:
                before = _find_config_file(original, part)
                now = _find_config_file(target, part)
                if before is None and now is None:
                    continue
                if (before is None or now is None or now.name != before.name or now.resolve() != now
                        or not now.is_file() or now.read_bytes() != (
                            updated if committed and part == "metrics" else before.read_bytes())):
                    raise HTTPException(409, f"{part} 配置已更改，请重新加载")

        check_parts(False)
        staged.replace(target / source.name)
        try:
            check_parts(True)
            clear_profile_caches()
            if read_profile(str(target))["metrics"] != cfg["metrics"]:
                raise HTTPException(409, "回读指标与预期不符，请重新加载")
        except Exception:
            source.replace(target / source.name)
            clear_profile_caches()
            raise
        return written, original_stamp, metric_stamp


class GroupFieldRequest(BaseModel):
    model_config = {"extra": "forbid"}

    metric_id: str = Field(min_length=1)
    old_field: str = Field(min_length=1)
    field: str = Field(min_length=1)


def _new_profile_parts(req: ProfileCreateRequest, name: str) -> dict[str, Any]:
    if req.fields is None and "fields" in req.model_fields_set:
        raise ValueError("fields 不能为 null，请提供至少一个字段")
    plan = None
    if req.metrics is not None or req.chapters is not None or req.sections is not None:
        from terminator.api.profile_plan import format_findings, validate_profile_plan

        plan = validate_profile_plan(req.model_dump(by_alias=True, exclude_unset=True))
        if not plan["ok"]:
            raise ValueError(format_findings(plan["findings"]))

    fields = req.fields or []
    names = [field.name for field in fields]
    _check_field_names(names)
    types = {f.name: "string" if f.type == "empty" else f.type for f in fields}
    roles = {f.name: f.role for f in fields}
    engine = req.engine or ("duckdb" if req.analysis is not None else None)
    data: dict[str, Any] = {
        "adapter": "field_pool" if fields else "excel", "required_fields": names,
    }
    if engine == "duckdb":
        data.update(engine=engine, portable=True, timezone="+08:00", dataset_id=dataset.new_id())
    else:
        data["es_index"] = f"profile.{name}_index" if name.startswith("_") else f"{name}_index"
        if engine:
            data["engine"] = engine
    aliases: dict[str, str] = {}
    for field in fields:
        header = (field.alias or "").strip() or field.name
        if header in aliases and aliases[header] != field.name:
            raise ValueError(f"来源表头「{header}」被多个字段使用")
        aliases[header] = field.name
    if fields:
        data.update(field_aliases=aliases, field_types=types, field_roles=roles)

    title = plan["title"] if plan else req.title or name
    metrics = plan["metrics"] if plan else []
    chapters = plan["chapters"] if plan else []
    sections = plan["sections"] if plan else {}
    outputs = {
        "markdown": [{"key": "report", "filename": f"{name}.md"}],
        "html": [{"key": "index", "filename": "index.html"}],
    } if fields or plan else {}
    group = req.group_field
    if req.engine == "duckdb" or req.analysis is not None:
        if not fields:
            raise ValueError("请先从 Excel 或 CSV 提取本次分析需要的字段")
        if plan and req.analysis is not None:
            raise ValueError("不能同时提交分析向导和完整指标设计")
        if not plan:
            return starter(name, title, data, group, req.analysis or AnalysisSetup(), outputs)
        if local(data):
            for item in metrics:
                local_support(item["module"], item.get("inputs"), metric_module(item["module"]))
    if not plan and group is None and fields:
        group = next((f.name for f in fields if f.type in ("string", "keyword") and f.role == "display"), None)
    if not plan and group is None and fields:
        metric = "total_records"
        section = "overview_summary"
        metrics.append({"id": metric, "module": "count_total"})
        chapters.append({
            "id": "overview", "number": 1, "title": "数据概览",
            "sections": [{"id": section, "title": "记录总数", "renderer": "table_section", "metrics": [metric]}],
        })
        sections[section] = {"blocks": [{
            "type": "template", "metric": metric,
            "text": "本次共 **{total}** 条记录。",
            "empty_text": "暂无数据。请确认已导入 Excel。",
        }]}
    if group is not None:
        if not any(f.name == group and f.type in ("string", "keyword") and f.role == "display" for f in fields):
            raise ValueError("分组字段必须是字段池中用于展示的分类字段")
        metric = "group_distribution"
        section = "group_summary"
        metrics.append({"id": metric, "module": "terms_distribution", "field": group})
        chapters.append({
            "id": "overview", "number": 1, "title": "数据概览",
            "sections": [{"id": section, "title": f"按{group}统计", "renderer": "table_section", "metrics": [metric]}],
        })
        sections[section] = {"blocks": [{
            "type": "table", "metric": metric, "rows": "items",
            "empty_text": "暂无分组统计。请确认已导入 Excel，且所选字段有可统计的数据。",
            "columns": [
                {"key": "key", "label": group},
                {"key": "count", "label": "数量", "format": "int"},
                {"key": "share_pct", "label": "占比", "format": "percent"},
            ],
        }]}

    return {
        "data": data,
        "metrics": {"metrics": metrics},
        "report": {"title": title, "outputs": outputs, "chapters": chapters},
        "render": {
            "theme": {"name": name, "primary_color": "#3B32F9"},
            "content_templates": {"report_title": title, "sections": sections},
        },
    }


def _pi_sidecar_url() -> str:
    return os.environ.get("PI_SIDECAR_URL", "http://127.0.0.1:8791").rstrip("/")


_SIDECAR_DOWN_HINT = "请确认 AI 对话服务已经启动（见部署说明），或者先联系管理员。"


class ChatReceiptEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: Literal[
        "turn_finished", "proposal_received", "proposal_blocked", "proposal_pending",
        "proposal_accepted", "proposal_rejected", "proposal_no_change", "proposal_undone",
        "proposal_redone", "proposal_saved", "proposal_expired",
    ]
    requestId: str = Field(pattern=r"^[a-f0-9]{32}$")
    turnId: str = Field(pattern=r"^[a-f0-9]{32}$")
    proposalId: str | None = Field(None, pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    stepId: str | None = Field(None, pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    draftId: str | None = Field(None, pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    saveRequestId: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    operationId: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    outcome: str | None = Field(None, pattern=r"^[a-z_]{1,48}$")


class ChatReceiptBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[ChatReceiptEvent] = Field(max_length=50)


class ChatReceiptAccepted(BaseModel):
    ok: bool
    accepted: int


class ChatQueue(BaseModel):
    conversationId: str = Field(min_length=1, max_length=120)
    controlId: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["steer", "followUp", "clear", "stop"]
    text: str = Field(default="", max_length=4000)


class ChatRequest(BaseModel):
    """同一对话复用 conversationId。切换用户或方案时更换标识，按需提供编辑上下文。"""

    conversationId: str = Field(..., description="对话 id，同一段对话用同一个")
    text: str = Field(..., description="用户这一句；手动压缩时为空")
    maintenance: Literal["compact"] | None = None
    profile: str | None = Field(None, description="当前 profile")
    context: dict[str, Any] | None = Field(
        None, description="编辑器上下文（当前小节、选中的块等）"
    )


def _chat_service_error(resp: httpx.Response) -> str:
    try:
        payload = resp.json()
    except ValueError:
        payload = None
    detail = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(detail, str) and detail.strip():
        return detail.strip()[:400]
    return f"对话服务返回 {resp.status_code}，请检查系统配置中的模型服务"


def _chat_payload(req: ChatRequest) -> tuple[dict[str, Any], model_service.ModelTurn]:
    compact_only = req.maintenance == "compact"
    if compact_only and req.text.strip():
        raise HTTPException(400, "压缩不发送新消息，请清空请求正文")
    if not req.text.strip() and not compact_only:
        raise HTTPException(400, "text 不能为空")
    if not req.conversationId.strip():
        raise HTTPException(400, "conversationId 必填")

    try:
        history = chat_store.completed_turns(req.conversationId, req.profile or "")
    except chat_store.ChatHistoryError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError:
        history = []
    live = runtime_settings.get_settings()
    model_turn = model_service.ModelTurn(live)
    if compact_only:
        control_id = (req.context or {}).get("controlId")
        if not isinstance(control_id, str) or not re.fullmatch(r"[a-f0-9]{32}", control_id):
            raise HTTPException(400, "缺少本轮压缩操作标识")
        return {
            "conversationId": req.conversationId, "text": "", "maintenance": "compact",
            "history": history, "profile": req.profile, "context": {"controlId": control_id},
            **model_turn.selection(),
        }, model_turn

    resolved_context, trial_receipt = trial_context.resolve_with_receipt(
        req.profile, req.conversationId, req.context, PROFILES_DIR, live
    )
    resolved_context.pop("dataEngine", None)
    if req.profile:
        root = PROFILES_DIR.resolve()
        target = root / req.profile
        if target.parent == root and target.resolve() == target and target.is_dir():
            path = _find_config_file(target, "data")
            if path and not path.is_symlink():
                from terminator.config.profile import _load_config_file

                try:
                    if local(_load_config_file(path)):
                        resolved_context["dataEngine"] = "duckdb"
                except (ValueError, ProfileError, OSError) as exc:
                    raise HTTPException(400, "当前方案的数据源配置无法读取，请检查后再对话") from exc
    payload = {
        "conversationId": req.conversationId,
        "text": req.text,
        "history": history,
        "profile": req.profile,
        "context": resolved_context,
        **model_turn.selection(),
    }
    if trial_receipt is not None:
        payload["trialReceipt"] = trial_receipt
    return payload, model_turn


def _request_trace(request: Request) -> RequestTrace:
    trace = getattr(request.state, "request_trace", None)
    if not isinstance(trace, RequestTrace):
        trace = RequestTrace(request.scope)
        request.state.request_trace = trace
    return trace


def _chat_trace_metadata(req: ChatRequest, payload: dict[str, Any], trial: dict[str, str] | None) -> dict[str, str]:
    context = payload.get("context") or {}
    if "planMode" in context:
        mode = "design"
    elif req.profile:
        mode = "edit"
    else:
        mode = "chat"
    if context.get("shortEdit"):
        selection = "short_edit"
    elif context.get("blockType"):
        selection = "block"
    elif context.get("sectionId"):
        selection = "section"
    elif context.get("moduleReference"):
        selection = "module"
    elif context.get("metricReference"):
        selection = "metric"
    else:
        selection = "none"
    trial_ref = "none"
    if trial:
        trial_ref = safe_token(trial.get("status"), "unknown", 32)
        if trial.get("reason"):
            trial_ref += ":" + safe_token(trial.get("reason"), "unknown", 32)
    return {
        "mode": mode,
        "selection": selection,
        "trial": trial_ref,
        "requested_model": payload["model"],
        "thinking": payload.get("thinkingLevel") or "default",
    }


def _log_chat_start(trace: RequestTrace, turn: str, meta: dict[str, str]) -> None:
    logger.info(
        "chat_round stage=start request_id=%s turn_id=%s mode=%s selection=%s trial_reference=%s requested_model=%s thinking=%s",
        trace.request_id, turn, meta["mode"], meta["selection"], meta["trial"],
        safe_token(meta["requested_model"], "-", 160), safe_token(meta["thinking"], "-", 64),
    )


def _require_strict_model_selection() -> None:
    try:
        resp = httpx.get(f"{_pi_sidecar_url()}/health", timeout=3.0)
    except httpx.ConnectError as exc:
        raise HTTPException(
            503, f"AI 对话服务没有启动，暂时不能对话。{_SIDECAR_DOWN_HINT}"
        ) from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(
            503, "AI 对话服务响应超时，无法确认能否严格使用所选模型。消息未发送，请检查服务状态后重试。"
        ) from exc
    data: Any = None
    try:
        data = resp.json()
    except ValueError:
        pass
    if (
        resp.status_code != 200
        or not isinstance(data, dict)
        or data.get("strictModelSelection") is not True
        or data.get("modelSelectionProtocol") != 3
    ):
        raise HTTPException(
            503,
            "AI 对话服务版本过旧或选模协议不兼容，无法保证按指定模型回答。消息未发送，请更新并重启对话服务后重试。",
        )


class ThemeSpec(BaseModel):
    """`render.theme` —— 报告主题色。前端拿它画画布与图表。"""

    name: str | None = None
    primary_color: str | None = None
    font_family: str | None = None


class BlockDataModel(BaseModel):
    """块的数据。形状随 metric 而变，所以保留任意附加字段。"""

    model_config = {"extra": "allow"}

    id: str | None = None


class BlockModel(BaseModel):
    """一个渲染块。`type` 决定前端用哪个组件画。"""

    type: str
    metric: str
    config: dict[str, Any] = Field(default_factory=dict)
    data: BlockDataModel | None = None
    sample: bool | None = None


class FindingItem(BaseModel):
    """一条速览条目：指标 key + 已渲染好的文案。"""

    model_config = {"extra": "allow"}

    metric: str | None = None
    text: str | None = None


class FindingsModel(BaseModel):
    """小节顶部的速览信息，由标题和指标条目组成。"""

    model_config = {"extra": "allow"}

    title: str | None = None
    items: list[FindingItem] = Field(default_factory=list)


class SectionModel(BaseModel):
    """一个小节。"""

    id: str
    title: str = ""
    headingTitle: str | None = None
    legacyTitle: str | None = None
    renderer: str = ""
    metrics: list[str] = Field(default_factory=list)
    intro: str = ""
    findings: FindingsModel | None = None
    blocks: list[BlockModel] = Field(default_factory=list)


class ChapterModel(BaseModel):
    """一章节，含若干小节。"""

    id: str
    number: int = 0
    title: str = ""
    headingTitle: str | None = None
    legacyTitle: str | None = None
    summary: Any | None = None
    guide: str = ""
    overview: str = ""
    sections: list[SectionModel] = Field(default_factory=list)


class ReportPreviewResponse(BaseModel):
    """/api/reports/preview 的响应。

    `mock` 是这份响应的诚信标记：为 true 时页面显示的是示例数据，
    不是真实分析结果。`mock_reason` 说明为什么降级 —— 后端把异常
    压成一句人话，前端直接显示，不自己猜。
    """

    profile: str
    mock: bool
    mock_reason: str | None = None
    dataset: responses.DatasetState | None = None
    sourceRevision: str | None = None
    previewReused: bool = False
    title: str = ""
    outputs: dict[str, Any] = Field(default_factory=dict)
    theme: ThemeSpec | None = None
    columnNotes: dict[str, str] = Field(default_factory=dict)
    overviewValues: dict[str, dict[str, str]] = Field(default_factory=dict)
    chapters: list[ChapterModel] = Field(default_factory=list)


class PreviewProgressResponse(BaseModel):
    stage: str
    done: int
    total: int
    message: str
    elapsedSeconds: int


class ModuleParam(BaseModel):
    """一个 module 参数。

    `type` / `desc` / `required` 来自 `PARAM_SCHEMA`；具体 module 可能带
    额外键（比如 `options`、`itemType`），所以放行附加字段。
    """

    model_config = {"extra": "allow"}

    key: str
    type: str = "any"
    desc: str = ""
    required: bool = False


class ModuleSchemaModel(BaseModel):
    """`/api/modules` 里的一条。

    `output_fields` 是模块产出的字段名，前端拿它判断「这个指标能出什么」——
    空的模块确实存在（`date_range` 就没有），所以不能设 required。
    """

    name: str
    params: list[ModuleParam]
    output_fields: list[str]
    execution: Literal["portable", "derived", "elasticsearch"] = "elasticsearch"
    result_schema: dict[str, Any] = Field(default_factory=dict)
    output_shape: str
    requires_llm: bool
    upstream_inputs: list[str]


class ModulesResponse(BaseModel):
    """/api/modules 的响应。"""

    modules: list[ModuleSchemaModel]


class ProfileMetaModel(BaseModel):
    """`/api/profiles` 里的一条。"""

    name: str
    description: str


class ProfilesResponse(BaseModel):
    """/api/profiles 的响应。"""

    profiles: list[ProfileMetaModel]


class HealthResponse(BaseModel):
    """服务版本、项目根目录与方案目录状态。数据源和模型连接需单独检查。"""

    ok: bool
    version: str
    repo: str
    profiles: bool


class ReportRunResponse(BaseModel):
    """后台任务已受理。使用 jobId 查询生成进度和产物。"""

    jobId: str


class ReportArtifactModel(BaseModel):
    """最新成品里的一个文件。只给前端展示和下载，不带磁盘路径。"""

    name: str
    size: int


class ReportLatestResponse(BaseModel):
    """/api/reports/latest 的响应。

    只返回打开预览需要的公开字段。日志、进度、磁盘路径、配置快照
    都留在任务表里，不给前端，也不出现在 OpenAPI。
    """

    id: str
    profile: str
    finishedAt: float | None
    stale: bool
    staleReason: str | None
    outputs: list[ReportArtifactModel]


class HistoryEntryModel(BaseModel):
    """一份历史报告及其归属、格式和生成时间。缺少清单时归属可能未知。"""

    name: str
    profile: str | None
    title: str
    generated_at: str
    generated_at_source: str
    formats: list[str]
    file_counts: dict[str, int]
    has_manifest: bool
    report_month: str | None = None
    next_month: str | None = None
    continuation_file: str | None = None


class ReportHistoryResponse(BaseModel):
    entries: list[HistoryEntryModel]


class HistoryFileModel(BaseModel):
    """历史产物里的一个文件。`rel` 是相对产物目录的路径，前端拿它拼 URL。"""

    rel: str
    name: str
    format: str
    size: int


class HistoryFilesResponse(BaseModel):
    name: str
    files: list[HistoryFileModel]


class HistoryImportCandidateModel(BaseModel):
    """#48：允许导入目录下可选的一份报告目录，前端直接选，不手填绝对路径。"""

    path: str
    name: str
    formats: list[str]
    generated_at: str
    title: str
    profile: str | None


class HistoryImportCandidatesResponse(BaseModel):
    candidates: list[HistoryImportCandidateModel]
    roots: list[str]


class HistoryImportRequest(BaseModel):
    """将允许的来源目录复制到报告目录，按 on_conflict 处理重名。"""

    source: str
    profile: str | None = None
    title: str = ""
    on_conflict: str = "reject"


class HistoryAdoptRequest(BaseModel):
    """为尚无归属的历史报告指定方案和可选标题。"""

    profile: str
    title: str = ""


class MetricPreviewResponse(BaseModel):
    """单指标试跑结果。先检查 requiresLLM 和 scope，确认后再允许推理。回退数据和错误提示不能作为真实统计结果。"""

    result_schema: dict[str, Any] | None = None
    requiresLLM: bool | None = None
    module: str | None = None
    reason: str | None = None
    mock: bool | None = None
    error: str | None = None
    trialId: str | None = None
    data: Any = None
    scope: dict[str, Any] | None = None


class SettingItemModel(BaseModel):
    """配置项及其脱敏状态。敏感项仅提供设置状态和脱敏提示。"""

    masked: bool
    value: str | None = None
    preview: str | None = None
    filled: bool


class SettingsGroupModel(BaseModel):
    """设置页的分组（Elasticsearch / 问答模型 / 报告模型 …）。"""

    key: str
    label: str
    fields: list[str]


class SettingsEffectiveModel(BaseModel):
    """**进程内实际生效**的模型配置。

    与磁盘上的 `.env` 对照着看：设置页显示新值、而这里是旧值时，
    就说明保存了但还没生效。`LLM_API_KEY` 只回长度，不回原值。
    """

    model_config = {"extra": "allow"}

    LLM_BASE_URL: str | None = None
    LLM_MODEL: str | None = None
    LLM_PROTOCOL: str | None = None
    LLM_AUTH_TYPE: str | None = None
    LLM_REASONING_EFFORT: str | None = None
    LLM_TIMEOUT_SECONDS: float | None = None
    LLM_CONTEXT_WINDOW: int | None = None
    LLM_API_KEY: str | None = None
    ES_URL: str | None = None
    ES_INDEX: str | None = None
    ES_VERIFY_CERTS: bool | None = None


class SettingsResponse(BaseModel):
    """/api/settings 的响应。"""

    settings: dict[str, SettingItemModel]
    groups: list[SettingsGroupModel]
    effective: SettingsEffectiveModel | None = None


def _profile_display_name(cfg: dict[str, Any], name: str) -> str:
    title = str((cfg.get("report") or {}).get("title") or "")
    index = str((cfg.get("data") or {}).get("es_index") or "")
    return title.replace("{report_period}", "").strip() or index.strip() or name


def _report_display_title(cfg: dict[str, Any], name: str) -> str:
    if (cfg.get("report") or {}).get("title"):
        return _profile_display_name(cfg, name)
    templates = (cfg.get("render") or {}).get("content_templates") or {}
    return str(templates.get("report_title") or "")


def _renamed_title(template: str, title: str) -> str:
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


def _merge_legacy_ledgers(submitted: dict[str, Any], existing: Any) -> dict[str, Any]:
    merged = {}
    for key, spec in submitted.items():
        previous = existing.get(key) if isinstance(existing, dict) else None
        previous = previous if isinstance(previous, dict) else {}
        old_sheets = previous.get("sheets")
        old_sheets = old_sheets if isinstance(old_sheets, list) else []
        sheets = []
        for index, sheet in enumerate(spec["sheets"]):
            old_sheet = old_sheets[index] if index < len(old_sheets) else None
            old_sheet = old_sheet if isinstance(old_sheet, dict) else {}
            updated = {**old_sheet, **sheet, "sheet_name": sheet.get("sheet_name")}
            if "title" not in sheet and updated.get("title") != sheet.get("sheet_name"):
                updated.pop("title", None)
            sheets.append(updated)
        merged[key] = {**previous, "metric": spec["metric"], "sheets": sheets}
    return merged


def _llm_preview_scope(
    profile: str, metric: dict[str, Any], *, plan: modules.PreviewPlan | None = None,
) -> dict[str, Any]:
    if plan is None:
        try:
            plan = modules.preview_plan(profile, metric, profiles_dir=PROFILES_DIR)
        except ProfileError:
            plan = modules.preview_plan(profile, metric, profiles_dir=PROFILES_DIR, profile_config={})
    target = plan.metrics[0]
    items = [
        {
            "id": item["id"], "module": item["module"],
            "role": "target" if item is target else "upstream",
            "requiresLLM": item["id"] in plan.llm_ids,
        }
        for item in plan.metrics
    ]
    items.extend(
        {"id": mid, "module": "", "role": "missing", "requiresLLM": False}
        for mid in plan.missing
    )
    try:
        from terminator.config.settings import get_settings

        model = get_settings().llm_model
    except Exception:
        model = ""
    count = len(plan.llm_ids)
    material = json.dumps([profile, model, plan.data, plan.metrics, sorted(plan.llm_ids)], default=str)
    return {
        "revision": hashlib.blake2s(material.encode(), digest_size=16).hexdigest(),
        "profile": profile,
        "module": target["module"],
        "metricId": target["id"],
        "model": model,
        "llmCalls": count,
        "items": items,
        "complete": not plan.missing,
        "note": (
            f"有 {count} 个指标可能使用大模型（{model or '模型未配置'}），每个指标可能调用多次。"
            if count else "已识别的指标无需调用大模型。"
        ),
    }


def create_app() -> FastAPI:
    app = FastAPI(
        title="Terminator Report API",
        description="Profile 驱动的报告生成引擎的 HTTP 薄壳",
        version=__version__,
    )
    from terminator.api.report_reading import review_router

    app.include_router(model_service.router)
    app.include_router(recovery_router(PROFILES_DIR, REPO_ROOT / "data" / "editor-recovery.sqlite3", _operation_version))
    from terminator.api.batch_delivery import batch_router
    app.include_router(batch_router(PROFILES_DIR, REPO_ROOT / "batch-delivery"))
    app.include_router(review_router(
        REPO_ROOT / "data" / "report_reviews", PROFILES_DIR,
        lambda plan, name: _new_profile_parts(ProfileCreateRequest.model_validate(plan), name),
        outputs_root=REPO_ROOT / "outputs",
    ))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-DAT-Turn-ID", "X-DAT-Revision-Before", "X-DAT-Revision-After"],
    )

    receipts = operations.Operations(REPO_ROOT / "data" / "operation-receipts.sqlite3")
    mutation_lock = asyncio.Lock()

    @app.middleware("http")
    async def lock_operation(request: Request, call_next):
        path = request.url.path
        write = request.method == "PUT" or (request.method == "POST" and (
            path == "/api/reports/run" or path.startswith("/api/operations/") or
            re.fullmatch(r"/api/profiles/[^/]+/(import|field-aliases|metrics)", path)
        ))
        if not write:
            return await call_next(request)
        async with mutation_lock:
            if path.startswith("/api/profiles/") or path == "/api/settings":
                with _jobs_lock:
                    guarded = [j["profile"] for j in _jobs.values() if j.get("operationId")
                               and j["status"] in ("queued", "running")]
                if guarded and (path == "/api/settings" or path.split("/")[3] in guarded):
                    return JSONResponse({"detail": "报告正在生成，请完成后再修改方案或设置"}, status_code=409)
            return await call_next(request)

    app.add_middleware(RequestLogMiddleware)


    @app.get("/api/modules", response_model=ModulesResponse)
    def list_modules() -> dict[str, Any]:
        return {"modules": modules.module_catalog()}


    @app.get("/api/profiles", response_model=ProfilesResponse)
    def list_profiles() -> dict[str, Any]:
        if not PROFILES_DIR.is_dir():
            return {"profiles": []}
        items = []
        for entry in sorted(PROFILES_DIR.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            try:
                cfg = read_profile_listing(str(entry))
            except Exception:
                continue
            items.append({"name": entry.name, "description": _profile_display_name(cfg, entry.name)})
        return {"profiles": items}


    from terminator.api.profile_plan import PROFILE_NAME_RE as _PROFILE_NAME_RE

    @app.post("/api/profiles", response_model=responses.ProfileCreated)
    def create_profile(req: ProfileCreateRequest) -> dict[str, Any]:
        name = (req.name or "").strip()
        if not _PROFILE_NAME_RE.fullmatch(name):
            raise HTTPException(
                400,
                "名称只能用小写字母、数字、下划线、连字符，长度 2-49，且不能以数字或连字符开头",
            )

        root = PROFILES_DIR.resolve()
        target = root / name
        source = (req.from_ or "").strip()
        src = None
        if source:
            if Path(source).name != source or source in {".", ".."}:
                raise HTTPException(400, "来源必须是 Profile 名称")
            src = root / source
            if src.resolve() != src or src.is_symlink():
                raise HTTPException(400, "来源 Profile 不能使用目录链接")
            if not src.is_dir():
                raise HTTPException(404, f"来源 profile 不存在: {source}")

        if source and {"metrics", "chapters", "sections", "fields", "engine", "analysis"} & req.model_fields_set:
            raise HTTPException(400, "复制方案时不能同时提交新设计")
        if source and req.group_field is not None:
            raise HTTPException(400, "复制 Profile 时不能指定分组字段")
        try:
            parts = _new_profile_parts(req, name) if src is None else {}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        try:
            target.mkdir(parents=True)
        except FileExistsError as exc:
            raise HTTPException(409, f"profile 已存在: {name}") from exc

        def reject_links(directory: str, entries: list[str]) -> list[str]:
            for entry in entries:
                path = Path(directory) / entry
                if path.is_symlink() or path.resolve() != path:
                    raise ValueError("来源 Profile 包含文件或目录链接")
            return []

        try:
            if src is not None:
                shutil.copytree(src, target, dirs_exist_ok=True, ignore=reject_links)
                copied = read_profile(str(target))["data"]
                if local(copied):
                    profiles_io.write_profile(target, {"data": {**copied, "dataset_id": dataset.new_id()}})
                if req.title:
                    report = {**load_profile(str(target))["report"], "title": req.title}
                    profiles_io.write_profile(target, {"report": report})
            else:
                profiles_io.write_profile(target, parts)
        except Exception as exc:
            shutil.rmtree(target, ignore_errors=True)
            clear_profile_caches()
            raise HTTPException(400, f"创建失败: {exc}") from exc

        try:
            clear_profile_caches()
            load_profile(str(target))
        except Exception as exc:
            shutil.rmtree(target, ignore_errors=True)
            clear_profile_caches()
            raise HTTPException(500, f"创建后无法加载，已回滚: {exc}") from exc

        return {"ok": True, "name": name, "from": source or None}

    @app.post("/api/profiles/plan-check", response_model=responses.ProfilePlanCheck)
    def check_profile_plan(req: dict[str, Any]) -> dict[str, Any]:
        """校验新方案的名称、字段、指标依赖、章节与内容块引用。返回方案和 findings，不创建目录或保留名称。"""
        from terminator.api.profile_plan import validate_profile_plan

        return validate_profile_plan(req, PROFILES_DIR)


    @app.post("/api/data/inspect", response_model=responses.InspectResult)
    def inspect_data(file: UploadFile = File(...)) -> dict[str, Any]:
        name = (file.filename or "").lower()
        if not name.endswith((".xlsx", ".xlsm", ".xls", ".csv")):
            raise HTTPException(400, "请选择 Excel 或 UTF-8 CSV 文件")
        limit = 20 * 1024 * 1024
        size = file.file.seek(0, io.SEEK_END)
        file.file.seek(0)
        if not size:
            raise HTTPException(400, "文件是空的")
        if size > limit:
            raise HTTPException(400, "文件超过 20MB，请先在本地裁剪")

        import datetime as dt

        import pandas as pd

        sheet_names = []
        try:
            if name.endswith(".csv"):
                stream = io.TextIOWrapper(file.file, encoding="utf-8-sig", newline="")
                try:
                    reader = csv.reader(stream, strict=True)
                    headers = next(reader, [])
                    rows = list(islice(reader, 20))
                finally:
                    stream.detach()
                if any(len(row) != len(headers) for row in rows if row):
                    raise ValueError("样例行的列数与表头不一致")
                rows = [row or [""] * len(headers) for row in rows]
            else:
                with pd.ExcelFile(file.file) as book:
                    sheet_names = list(book.sheet_names)
                    frame = book.parse(0, header=None, nrows=21, dtype=object, keep_default_na=False)
                records = frame.itertuples(index=False, name=None)
                headers = ["" if pd.isna(value) else str(value) for value in next(records, ())]
                rows = list(records)
            if not headers:
                raise ValueError("没有可用表头")
            _check_field_names(headers)
        except UnicodeDecodeError as exc:
            raise HTTPException(400, "CSV 必须使用 UTF-8 编码（可带 BOM）") from exc
        except Exception as exc:
            raise HTTPException(400, f"读取失败: {exc}") from exc

        from terminator.analysis.portable.definition import input_datetime, instant

        def is_datetime(value: Any) -> bool:
            if isinstance(value, dt.date):
                return True
            try:
                instant(input_datetime(str(value).strip()))
                return True
            except (ValueError, OverflowError):
                return False

        def infer(values: list[Any]) -> str:
            if not values:
                return "empty"
            if all(is_datetime(v) for v in values):
                return "datetime"
            if all(re.fullmatch(r"[+-]?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?", str(v).strip()) for v in values):
                return "number"
            return "string"

        fields = []
        for i, header in enumerate(headers):
            values = [row[i] for row in rows if pd.notna(row[i]) and str(row[i]).strip()]
            fields.append({"name": header, "type": infer(values), "sample": [str(v)[:40] for v in values[:3]]})
        return {
            "ok": True,
            "filename": file.filename,
            "sheets": sheet_names,
            "activeSheet": sheet_names[0] if sheet_names else None,
            "rowSampleCount": len(rows),
            "fields": fields,
        }

    def linked_profile(name: str):
        target = PROFILES_DIR.resolve() / name
        if not target.is_dir() or target.resolve() != target or target.parent != PROFILES_DIR.resolve():
            raise HTTPException(404, "未找到这个方案")
        data = read_profile(str(target)).get("data") or {}
        if not local(data):
            raise HTTPException(400, "辅助字典只可在本地 DuckDB 方案中使用")
        return target, data

    @app.get("/api/profiles/{name}/linked-sources")
    def linked_sources(name: str) -> dict[str, Any]:
        from terminator.data.link_sources import inventories

        try:
            target, data = linked_profile(name)
            return inventories(target, data)
        except (ValueError, ProfileError) as exc:
            raise HTTPException(400, str(exc)) from exc

    def dictionary_csv(file: UploadFile):
        from terminator.data.link_sources import MAX_BYTES

        if not (file.filename or "").lower().endswith(".csv"):
            raise HTTPException(400, "请选择 CSV；编号会按原文本读取")
        raw = file.file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise HTTPException(400, "辅助字典文件不能超过 12 MiB")
        return raw

    @app.post("/api/profiles/{name}/linked-sources/audit-file")
    def audit_link_file(name: str, file: UploadFile = File(...), candidate: str = Form(...)) -> dict[str, Any]:
        from terminator.data.link_sources import csv_rows, key_audit, keys

        try:
            linked_profile(name)
            fields = keys(candidate)
            headers, rows = csv_rows(dictionary_csv(file))
            if not set(fields) <= set(headers):
                raise ValueError("文件缺候选键字段：" + "、".join(sorted(set(fields)-set(headers))))
            stats, samples, note = key_audit(enumerate(rows, 2), fields, "本次所选原始 CSV（未导入）")
            return {"summary": stats, "samples": samples, "note": note}
        except (ValueError, ProfileError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/profiles/{name}/linked-sources/auxiliary")
    def write_auxiliary(name: str, file: UploadFile = File(...), expected_version: int = Form(...)) -> dict[str, Any]:
        from terminator.data.link_sources import inventories, publish_auxiliary

        try:
            target, data = linked_profile(name)
            publish_auxiliary(target, data, dictionary_csv(file), expected_version)
            preview_cache.clear(target)
            return inventories(target, data)
        except (ValueError, ProfileError) as exc:
            raise HTTPException(409 if "版本" in str(exc) and "变更" in str(exc) else 400, str(exc)) from exc

    @app.post("/api/profiles/{name}/import/headers")
    def read_import_headers(name: str, file: UploadFile = File(...)) -> dict[str, Any]:
        """预检 Excel / CSV（100 MiB）或按列名合并的 ZIP（256 MiB），返回映射、缺列及跳过清单。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        from terminator.api.file_check import diagnose
        from terminator.api.header_map import suggest

        shown, lowered = _check_import_file(file)
        revision = _operation_version(target)
        try:
            data = read_profile(str(target)).get("data") or {}
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        archive = None
        try:
            if lowered.endswith(".zip"):
                archive = read_archive(file.file, data)
                headers, sample_rows, sheet_names, active_sheet = archive.headers, archive.samples, [], None
            else:
                headers, sample_rows, sheet_names, active_sheet = _read_header_and_rows(file.file, lowered)
            digest = operations.file_digest(file)
            local_info = {}
            if local(data):
                from terminator.data.excel_loader import _engine, read_sheet

                if not archive:
                    file.file.seek(0)
                    suffix = ".csv" if lowered.endswith(".csv") else ".xlsx"
                    rows = len(read_sheet(file.file, suffix=suffix, sheet_name=data.get("sheet_name") or 0,
                                          usecols=[0], engine=_engine()))
                else:
                    rows = archive.summary["rows"]
                local_info = {"dataset": source_info(target, data), "rowCount": rows}
            preview = {
                **local_info,
                "filename": shown,
                "headers": headers,
                "sha256": digest,
                "revision": revision,
                "mapping": suggest(headers, data, sample_rows),
                "check": diagnose(filename=shown, headers=headers, sample_rows=sample_rows,
                                  sheet_names=sheet_names, active_sheet=active_sheet, data=data),
            }
            if archive:
                if _operation_version(target) != revision:
                    raise HTTPException(409, "预检时方案已变化，请重新选择 ZIP")
                preview["archive"] = archive.summary
                preview["archiveToken"] = receipts.archives.save((name, revision, shown, digest), archive)
                archive = None
            return preview
        except UnicodeDecodeError as exc:
            raise HTTPException(400, "CSV 必须使用 UTF-8 编码（可带 BOM）") from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(400, f"读取失败: {exc}") from exc
        finally:
            if archive:
                archive.stream.close()

    @app.post("/api/profiles/{name}/field-aliases")
    async def save_field_aliases(name: str, body: dict[str, Any]) -> dict[str, Any]:
        """将 aliases 中的来源表头映射到内部字段名，按 remove 列表删除旧表头。只更新方案的 field_aliases。单次导入的临时映射不会自动保存。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        aliases = body.get("aliases")
        if not isinstance(aliases, dict):
            raise HTTPException(400, "aliases 必须是 {源表头: 目标字段} 这样的对象")

        from terminator.api.profiles_io import write_profile
        from terminator.config.profile import read_profile

        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        data = dict(cfg.get("data") or {})
        fields = {str(k) for k in (data.get("field_types") or {})}

        merged = dict(data.get("field_aliases") or {})
        changed: list[str] = []
        for source, field in aliases.items():
            source_text = str(source).strip()
            field_text = str(field or "").strip()
            if not source_text:
                continue
            if not field_text:
                if source_text in merged:
                    merged.pop(source_text)
                    changed.append(source_text)
                continue
            if field_text not in fields:
                raise HTTPException(400, f"「{source_text}」映射到了不存在的字段「{field_text}」")
            if merged.get(source_text) != field_text:
                merged[source_text] = field_text
                changed.append(source_text)

        for source in body.get("remove") or []:
            key = str(source).strip()
            if key and key in merged:
                merged.pop(key)
                changed.append(key)

        if not changed:
            return {"ok": True, "changed": [], "fieldAliases": merged}

        by_field: dict[str, str] = {}
        for source, field in merged.items():
            if field in by_field:
                raise HTTPException(
                    400, f"两个源表头都指向「{field}」：{by_field[field]} / {source}"
                )
            by_field[field] = source

        data["field_aliases"] = merged
        try:
            write_profile(target, {"data": data})
        except ValueError as exc:
            raise HTTPException(400, f"写方案失败：{exc}") from exc

        return {"ok": True, "changed": changed, "fieldAliases": merged}

    def import_archive_data(
        target: Path, shown: str, archive: Archive, recreate: bool, mapping: dict[str, str] | None,
        *, revision: str | None = None,
    ) -> dict[str, Any]:
        from terminator.agent_core import TerminatorAgent
        from terminator.api.modules import es_reachable

        with archive.stream, TemporaryDirectory(prefix="dat_zip_") as tmp:
            try:
                cfg = read_profile(str(target))
                is_local = local(cfg["data"])
                expected = source_info(target, cfg["data"])["version"] if is_local else None
                if not is_local and not es_reachable(cfg):
                    raise HTTPException(503, "Elasticsearch 连不上，先启动 ES 再导入")
                overrides = archive.write_parts(Path(tmp), cfg.get("data") or {}, mapping)
                if revision and _operation_version(target) != revision:
                    raise HTTPException(409, "方案或运行配置已变化，请重新选择 ZIP")
                result = TerminatorAgent().import_data(
                    Path(tmp), recreate_index=recreate, profile_path=str(target), overrides=overrides,
                    **({"expected_version": expected} if is_local else {}),
                )
                if not is_local and result.get("success"):
                    preview_cache.mark_es_import(result["index"])
                clear_profile_caches()
            except (ValueError, ProfileError) as exc:
                raise HTTPException(400, f"导入失败：{exc}") from exc
            except HTTPException:
                raise
            except Exception as exc:
                logger.exception("ZIP import failed for profile %s", target.name)
                raise HTTPException(500, "ZIP 导入失败，请核对服务日志与索引状态") from exc

        recognized: list[str] = []
        if result["success"]:
            try:
                recognized = _backfill_field_pool(target, archive.headers, mapping or {}, archive.samples)
            except Exception:
                logger.warning("回填字段池失败: %s", target.name, exc_info=True)
        return {
            "ok": True, "filename": shown, "recreated": recreate, "fieldsRecognized": recognized,
            "archive": {**archive.summary, "updated": result.get("updated", 0)},
            **({"dataset": result["dataset"]} if "dataset" in result else {}),
            **{k: result.get(k) for k in ("index", "total", "success", "failed", "conversionIssues")},
        }

    @app.post("/api/profiles/{name}/import", response_model=responses.DataImported)
    def import_profile_data(
        name: str,
        file: UploadFile = File(...),
        recreate: bool = False,
        mapping: str | None = Form(None),
    ) -> dict[str, Any]:
        """按当前方案导入 Excel、CSV 或 ZIP。本地默认追加，替换也保留以前的版本。"""
        return import_upload(name, file, recreate, mapping)

    def import_upload(name: str, file: UploadFile, recreate: bool, mapping: str | None,
                      revision: str | None = None) -> dict[str, Any]:
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        shown, lowered = _check_import_file(file)

        from terminator.api.modules import es_reachable
        from terminator.config.profile import clear_profile_caches, read_profile

        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        if lowered.endswith(".zip"):
            try:
                resolved = json.loads(mapping) if mapping else None
                if resolved is not None and (not isinstance(resolved, dict) or
                                             any(not isinstance(v, str) for v in resolved.values())):
                    raise ValueError("mapping 必须是 {源表头: 目标字段} 这样的对象")
                archive = read_archive(file.file, cfg.get("data") or {})
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            return import_archive_data(target, shown, archive, recreate, resolved, revision=revision)

        is_local = local(cfg["data"])
        expected = source_info(target, cfg["data"])["version"] if is_local else None
        if revision and _operation_version(target) != revision:
            raise HTTPException(409, "方案或数据版本已变化，请重新选择文件")
        if not is_local and not es_reachable(cfg):
            raise HTTPException(503, "Elasticsearch 连不上，先启动 ES 再导入")

        overrides: dict[str, Any] = {}
        if mapping:
            import json as _json

            try:
                resolution = _json.loads(mapping)
            except _json.JSONDecodeError as exc:
                raise HTTPException(400, f"mapping 不是合法 JSON：{exc}") from exc
            if not isinstance(resolution, dict):
                raise HTTPException(400, "mapping 必须是 {源表头: 目标字段} 这样的对象")

            from terminator.api.header_map import apply as _apply_mapping

            try:
                headers, *_ = _read_header_and_rows(file.file, lowered, sample=0)
                applied = _apply_mapping(resolution, headers, cfg.get("data") or {})
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            overrides = {"field_aliases": applied["field_aliases"]}
            applied_mapping = resolution
        else:
            applied_mapping = None

        suffix = ".csv" if lowered.endswith(".csv") else ".xlsx"
        try:
            from terminator.agent_core import TerminatorAgent

            with TemporaryDirectory(prefix="dat_import_") as tmp:
                staged = Path(tmp) / f"upload{suffix}"
                file.file.seek(0)
                with staged.open("wb") as output:
                    shutil.copyfileobj(file.file, output)
                agent = TerminatorAgent()
                result = agent.import_data(
                    staged,
                    recreate_index=bool(recreate),
                    profile_path=str(target),
                    overrides=overrides or None,
                    **({"expected_version": expected} if is_local else {}),
                )
            if not is_local and result.get("success"):
                preview_cache.mark_es_import(result["index"])
            clear_profile_caches()
        except ValueError as exc:
            raise HTTPException(400, f"导入失败：{exc}") from exc
        except Exception as exc:
            logger.exception("import failed for profile %s", name)
            raise HTTPException(500, f"导入失败：{exc}") from exc

        fields_recognized: list[str] = []
        if not cfg["data"].get("field_types"):
            try:
                file.file.seek(0)
                headers_for_pool, sample_rows, _, _ = _read_header_and_rows(file.file, lowered)
                fields_recognized = _backfill_field_pool(
                    target, headers_for_pool, applied_mapping or {}, sample_rows
                )
            except Exception:
                logger.warning("回填字段池失败: %s", name, exc_info=True)

        return {
            "ok": True,
            "filename": shown,
            "index": str(result.get("index") or ""),
            "total": int(result.get("total") or 0),
            "success": int(result.get("success") or 0),
            "failed": int(result.get("failed") or 0),
            "recreated": bool(recreate),
            "conversionIssues": result.get("conversionIssues"),
            "fieldsRecognized": fields_recognized,
            **({"dataset": result["dataset"]} if "dataset" in result else {}),
        }

    @app.get("/api/profiles/{name}/template")
    def download_template(name: str) -> StreamingResponse:
        """按方案字段导出空白 Excel 模板。首张工作表使用来源表头，缺少别名时使用字段名。说明和示例不占用数据行。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        from terminator.config.profile import read_profile
        from terminator.data.fill_template import build_template, template_filename

        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        title = str(((cfg.get("report") or {}).get("title")) or name)
        try:
            payload = build_template(cfg["data"], title=f"{title} 填报模板")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            logger.exception("template build failed for %s", name)
            raise HTTPException(500, f"生成模板失败：{exc}") from exc

        filename = template_filename(name)
        # 文件名可能含中文，必须走 RFC 5987 的 filename*，否则下载会乱码。
        from urllib.parse import quote

        disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return StreamingResponse(
            io.BytesIO(payload), media_type=media, headers={"Content-Disposition": disposition}
        )

    @app.get(
        "/api/profiles/{name}/backup",
        response_class=StreamingResponse,
        responses={
            200: {
                "content": {"application/x-ndjson": {"schema": {"type": "string", "format": "binary"}}},
                "headers": {"X-Backup-Records": {"schema": {"type": "integer", "minimum": 0}}},
            },
            400: {"description": "方案配置无效"},
            404: {"description": "方案或索引不存在"},
            503: {"description": "无法完整导出备份"},
        },
    )
    def export_backup(name: str) -> BackupDownload:
        """导出索引记录为 JSONL，每行含 _id 和 _source。核对同一次查询的总数后才开始下载。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")
        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc
        settings = runtime_settings.get_settings()
        if local(cfg["data"]):
            raise HTTPException(400, "本地数据集保留历史版本，不使用 ES 索引备份")
        if cfg["data"].get("row_filters"):
            raise HTTPException(400, "当前方案有行级筛选，不能导出完整索引")
        index = str((cfg.get("data") or {}).get("es_index") or settings.es_index or "").strip()
        if not index:
            raise HTTPException(400, "这个方案没有配置索引名（data.es_index），不知道要备份哪个索引")
        if not modules.es_reachable(cfg):
            raise HTTPException(503, "Elasticsearch 连不上，无法导出备份。先确认数据源可用再试。")
        return export_index(name, index, settings)


    @app.get("/api/profiles/{name}/ledgers", response_model=responses.LedgersResult)
    def get_ledgers(name: str) -> dict[str, Any]:
        """读取方案的台账配置及工作表定义，不执行指标或生成文件。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        render = cfg.get("render") or {}
        raw = render.get("ledgers") or {}

        ledgers = []
        for key, spec in (raw or {}).items():
            if not isinstance(spec, dict):
                continue
            sheets = []
            for sheet in spec.get("sheets") or []:
                if not isinstance(sheet, dict):
                    continue
                sheets.append(
                    {
                        "sheetName": sheet.get("sheet_name") or "",
                        "rows": sheet.get("rows") or "",
                        "columns": [
                            {
                                "key": str(c.get("key", "")),
                                "label": str(c.get("label", "")),
                                "options": {k: v for k, v in c.items() if k not in {"key", "label"}},
                            }
                            for c in (sheet.get("columns") or [])
                            if isinstance(c, dict)
                        ],
                        "options": {k: v for k, v in sheet.items() if k not in {"sheet_name", "rows", "columns"}},
                    }
                )
            ledgers.append(
                {
                    "key": key,
                    "metric": spec.get("metric") or "",
                    "sheets": sheets,
                    "options": {k: v for k, v in spec.items() if k not in {"metric", "sheets"}},
                }
            )

        return {"profile": name, "count": len(ledgers), "ledgers": ledgers,
                "revision": _operation_version(target)}

    @app.put("/api/profiles/{name}/ledgers", response_model=responses.LedgersSaved)
    def put_ledgers(name: str, body: dict[str, Any]) -> dict[str, Any]:
        """只更新 render.ledgers。提交完整配置时传 replace=true。省略时按台账键和工作表位置保留未提交的旧字段。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        raw = body.get("ledgers")
        if not isinstance(raw, dict):
            raise HTTPException(400, "ledgers 必须是对象")

        for key, spec in raw.items():
            if not isinstance(spec, dict):
                raise HTTPException(400, f"台账 {key} 必须是对象")
            if not str(spec.get("metric") or "").strip():
                raise HTTPException(400, f"台账 {key} 缺少 metric")
            sheets = spec.get("sheets")
            if not isinstance(sheets, list) or not sheets:
                raise HTTPException(400, f"台账 {key} 至少要有一个工作表")
            for i, sheet in enumerate(sheets):
                if not isinstance(sheet, dict):
                    raise HTTPException(400, f"台账 {key} 的工作表 {i} 必须是对象")
                if not str(sheet.get("rows") or "").strip():
                    raise HTTPException(400, f"台账 {key} 的工作表 {i} 缺少 rows")
                cols = sheet.get("columns")
                if not isinstance(cols, list) or not cols:
                    raise HTTPException(400, f"台账 {key} 的工作表 {i} 至少要有一列")

        clear_profile_caches()
        try:
            cfg = load_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        render = dict(cfg.get("render") or {})
        if body.get("replace") is True:
            render["ledgers"] = raw
        else:
            render["ledgers"] = _merge_legacy_ledgers(raw, render.get("ledgers"))

        try:
            written = profiles_io.write_profile(target, {"render": render})
        except Exception as exc:
            raise HTTPException(400, f"写入失败: {exc}") from exc

        try:
            clear_profile_caches()
            reloaded = load_profile(str(target))
        except Exception as exc:
            raise HTTPException(500, f"写回后无法重新加载: {exc}") from exc

        back = ((reloaded.get("render") or {}).get("ledgers") or {})
        return {"ok": True, "written": written, "count": len(back)}

    def read_profile_for_editor(name: str) -> tuple[Path, dict[str, Any]]:
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")
        try:
            return target, load_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

    def editor_fields(data: dict[str, Any]) -> tuple[list[responses.SemanticField], list[str]]:
        try:
            fields = semantic_fields(data)
        except ValueError:
            fields = []
        try:
            groups = group_fields(data)
        except ValueError:
            groups = []
        return fields, groups

    @app.get("/api/profiles/{name}/editor-context", response_model=responses.ProfileEditorContext)
    def get_editor_context(name: str) -> dict[str, Any]:
        """返回工作台的指标与字段候选。正文结构仍来自报告预览接口。"""
        _, cfg = read_profile_for_editor(name)
        data = cfg["data"]
        fields, groups = editor_fields(data)
        return {
            "parts": {
                "data": {key: data[key] for key in ("required_fields", "field_types") if key in data},
                "metrics": {"metrics": cfg["metrics"].get("metrics") or []},
            },
            "fields": fields,
            "groupFields": groups,
        }

    @app.get("/api/profiles/{name}", response_model=responses.ProfileDetail)
    def get_profile(name: str) -> dict[str, Any]:
        target, cfg = read_profile_for_editor(name)
        payload = profiles_io.profile_to_json(cfg, target)
        if local(cfg["data"]):
            payload["dataset"] = source_info(target, cfg["data"])
        payload["revision"] = _operation_version(target)
        fields, groups = editor_fields(cfg["data"])
        payload["fields"] = fields
        payload["dimensions"] = [f["name"] for f in fields if f["role"] == "dimension"]
        payload["measures"] = [f["name"] for f in fields if f["role"] == "measure"]
        payload["groupFields"] = groups
        return payload

    @app.post("/api/profiles/{name}/metrics", response_model=responses.MetricCreated, status_code=201)
    def create_metric(name: str, req: MetricCreateRequest, response: Response) -> dict[str, Any]:
        root = PROFILES_DIR.resolve()
        target = root / name
        if target.parent != root or target.resolve() != target or not target.is_dir():
            raise HTTPException(404, "Profile 不存在或是链接")
        with _jobs_lock:
            if any(job["profile"] == name and job["status"] in ("queued", "running") for job in _jobs.values()):
                raise HTTPException(409, "报告正在运行，暂不能新增指标")
            def profile_state():
                return _profile_config_snapshot(str(target)), runtime_settings.get_settings().model_dump(mode="json")

            try:
                before = profile_state()
            except (OSError, ProfileError, ValueError):
                before = None
            try:
                written, original_stamp, metric_stamp = _append_metric(target, req)
            except (ProfileError, ValueError) as exc:
                raise HTTPException(400, str(exc)) from exc
            # The staged input must be the same metrics file as the initial snapshot.
            # Another writer may have committed after that snapshot, before staging.
            if before is not None and before[0].get("metrics") == original_stamp:
                snapshot, settings = before
                expected = {**snapshot, "metrics": metric_stamp}
                try:
                    unchanged = profile_state() == (expected, settings)
                except (OSError, ProfileError, ValueError):
                    unchanged = False
                if unchanged:
                    response.headers["X-DAT-Revision-Before"] = operations.digest([name, snapshot, settings])
                    response.headers["X-DAT-Revision-After"] = operations.digest([name, expected, settings])
        return {"ok": True, "id": req.id, "written": written}

    @app.get("/api/profiles/{name}/field-impact", response_model=responses.FieldImpact)
    def get_field_impact(name: str, field: str, change: str = "delete", newType: str = "") -> dict[str, Any]:
        """列出字段变更影响的引用。change 支持 delete、rename 和 retype。更改类型时可传 newType 检查类型组兼容性。本操作只读。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")
        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        known = list((cfg.get("data") or {}).get("field_types") or {})
        if field not in known:
            raise HTTPException(404, f"字段不存在：{field}")
        if change not in ("delete", "rename", "retype"):
            raise HTTPException(400, f"不支持的变更类型：{change}（可选：delete、rename、retype）")
        return describe_impact(cfg, field, change=change, new_type=newType or None)

    @app.put("/api/profiles/{name}/fields", response_model=responses.FieldsSaved)
    def put_profile_fields(name: str, body: dict[str, Any]) -> dict[str, Any]:
        """更新方案字段定义并回读，保留其他配置。若写入前方案已被其他操作修改，返回 409。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")
        if body.get("expectedRevision") is not None and body["expectedRevision"] != _operation_version(target):
            raise HTTPException(409, "正式版本已变化，重新打开报告核对草稿")
        with _jobs_lock:
            if any(job["profile"] == name and job["status"] in ("queued", "running") for job in _jobs.values()):
                raise HTTPException(409, "报告正在运行，暂不能更改字段定义")
            try:
                return write_fields(target, body.get("fields"))
            except FieldsConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except (ProfileError, ValueError) as exc:
                raise HTTPException(400, str(exc)) from exc

    @app.put("/api/profiles/{name}/group-field", response_model=responses.WriteResult)
    def put_group_field(name: str, req: GroupFieldRequest) -> dict[str, Any]:
        target = PROFILES_DIR.resolve() / name
        if target.resolve() != target or target.parent != PROFILES_DIR.resolve() or not target.is_dir():
            raise HTTPException(404, "Profile 不存在")
        with _jobs_lock:
            if any(job["profile"] == name and job["status"] in ("queued", "running") for job in _jobs.values()):
                raise HTTPException(409, "报告正在运行，暂不能更改分组字段")
            try:
                written = change_group_field(target, req.metric_id, req.old_field, req.field)
            except GroupConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except (ProfileError, ValueError) as exc:
                raise HTTPException(400, str(exc)) from exc
        return {"ok": True, "written": written}

    @app.put("/api/profiles/{name}/title", response_model=responses.ProfileRenamed)
    def put_profile_title(name: str, body: dict[str, Any]) -> dict[str, Any]:
        """仅修改报告标题，保留方案标识、章节和输出配置。标题不能为空、超过 50 个字符或包含路径分隔符及控制字符。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        title = str(body.get("title") or "").strip()
        if not title:
            raise HTTPException(400, "显示名不能为空")
        if len(title) > 50:
            raise HTTPException(400, f"显示名最多 50 个字（现在 {len(title)} 个）")
        bad = [ch for ch in title if ch in '/\\:*?"<>|' or ord(ch) < 32]
        if bad:
            raise HTTPException(
                400, f"显示名不能包含这些字符：{' '.join(sorted(set(bad)))}"
            )

        if ".." in title or "{report_period}" in title:
            raise HTTPException(400, "显示名不能包含 .. 或日期占位符 {report_period}")

        cfg = read_profile(str(target))
        report = dict(cfg.get("report") or {})
        if _profile_display_name(cfg, name) == title:
            return {"ok": True, "unchanged": True, "title": title}

        lower = title.lower()
        for other in sorted(PROFILES_DIR.iterdir()) if PROFILES_DIR.is_dir() else []:
            if not other.is_dir() or other.name == name:
                continue
            try:
                other_title = _profile_display_name(read_profile(str(other)), other.name)
            except Exception:
                continue
            if other_title.strip().lower() == lower:
                raise HTTPException(
                    400, f"已经有 profile 叫这个名了：{other.name}"
                )

        report["title"] = _renamed_title(str(report.get("title") or ""), title)
        try:
            written = profiles_io.write_profile(target, {"report": report})
        except Exception as exc:
            raise HTTPException(400, f"写入失败: {exc}") from exc

        clear_profile_caches()
        actual = (read_profile(str(target)).get("report") or {}).get("title")
        if actual != report["title"]:
            raise HTTPException(500, "写回后的报告标题与预期不符")
        return {"ok": True, "title": title, "written": written}

    @app.put("/api/profiles/{name}", response_model=responses.ProfileSaved)
    def put_profile(name: str, body: dict[str, Any]) -> dict[str, Any]:
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")
        if body.get("expectedRevision") is not None and body["expectedRevision"] != _operation_version(target):
            raise HTTPException(409, "正式版本已变化，重新打开报告核对草稿")
        try:
            validate_binding(body, read_profile(str(target))["data"])
            written = profiles_io.write_profile(target, body)
        except Exception as exc:
            raise HTTPException(400, f"写入失败: {exc}") from exc
        try:
            keep_results = all(Path(filename).stem in {"report", "render"} for filename in written)
            clear_profile_caches(keep_preview_results=keep_results)
            reloaded = load_profile(str(target))
        except Exception as exc:
            raise HTTPException(500, f"写回后无法重新加载: {exc}") from exc
        return {"ok": True, "written": written, "reloadedParts": sorted(k for k in reloaded if k != "_dir")}


    @app.post("/api/metrics/preview", response_model=MetricPreviewResponse, response_model_exclude_none=True)
    def preview_metric(
        req: PreviewRequest, request: Request,
        x_dat_preview_key: str | None = Header(default=None, pattern=r"^[a-f0-9]{32}$"),
    ) -> dict[str, Any]:
        """试跑目标指标及其上游依赖。allowLLM 默认为 false。若返回 requiresLLM，请先向用户展示 scope，确认后再提交授权。范围变化时须重新确认。"""
        metric = dict(req.metric or {})
        module_name = str(metric.get("module") or "")
        if not module_name:
            raise HTTPException(400, "metric.module 必填")
        try:
            plan = modules.preview_plan(req.profile, metric, profiles_dir=PROFILES_DIR)
            plan.require_complete()
        except (ValueError, TypeError, AttributeError, ProfileError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc

        if plan.llm_ids or req.scopeRevision is not None:
            scope = _llm_preview_scope(req.profile, metric, plan=plan)
            if req.scopeRevision is not None and req.scopeRevision != scope["revision"]:
                raise HTTPException(409, "模型或试跑范围已变化，请重新发起试跑并确认")
            if plan.llm_ids and not req.allowLLM:
                return {
                    "requiresLLM": True,
                    "module": module_name,
                    "reason": "目标或上游指标可能调用大模型，确认后仅对本次试跑放行",
                    "scope": scope,
                }


        try:
            live = runtime_settings.get_settings()
            with preview_progress.observe(PROFILES_DIR / req.profile, x_dat_preview_key, trial=True, request=request) as progress:
                result = modules.run_metric_preview(
                    req.profile, metric, allow_llm=req.allowLLM, plan=plan, settings=live,
                    **({"on_progress": progress} if progress else {}),
                )
        except PreviewCancelled as exc:
            logger.info("Metric trial stopped at progress checkpoint")
            raise HTTPException(409, str(exc)) from exc
        except Exception as exc:
            if local(plan.data) or plan.data.get("portable") or plan.data.get("row_filters") or has_analysis(plan.metrics):
                raise HTTPException(400, f"真实试跑失败：{_describe_failure(exc)}") from exc
            return {"mock": True, "error": str(exc), "data": mock_data.metric_preview(module_name, metric)}
        coverage = result.pop("_preview_coverage", None) if module_name == "terms_distribution" else None
        trial_id = trial_context.record(
            req.profile, req.trialFor, plan, result, coverage, live,
        ) if req.trialFor else None
        return {"mock": False, "data": result, "trialId": trial_id,
                "result_schema": modules.describe(module_name, metric, result)}

    @app.post("/api/profiles/{name}/ledgers/dry-run", response_model=responses.LedgerPreview)
    def dry_run_ledgers(name: str, body: dict[str, Any]) -> dict[str, Any]:
        """按 config 中的台账草稿取数，按 limit 返回各工作表的预览行。检查每张表的错误信息，不写入工作簿。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        config = body.get("config")
        if not isinstance(config, dict) or not config:
            raise HTTPException(400, "config 必须是非空的台账配置对象")

        try:
            limit = int(body.get("limit") or 5)
        except (TypeError, ValueError):
            limit = 5
        limit = max(1, min(limit, 50))

        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc
        from terminator.render.xlsx_ledger import preview_sheet

        metric_defs = {
            str(m.get("id")): m
            for m in ((cfg.get("metrics") or {}).get("metrics") or [])
            if isinstance(m, dict) and m.get("id")
        }

        snap = None
        if local(cfg["data"]):
            try:
                snap = dataset.current(target, cfg["data"])
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        sheets_out: list[dict[str, Any]] = []
        fallback_note: dict[str, str] = {}
        data_cache: dict[str, Any] = {}

        for ledger_key, spec in config.items():
            if not isinstance(spec, dict):
                sheets_out.append({"ledger": ledger_key, "error": "台账配置必须是对象"})
                continue
            metric_id = str(spec.get("metric") or "").strip()
            if not metric_id:
                sheets_out.append({"ledger": ledger_key, "error": "缺少 metric"})
                continue

            metric_def = metric_defs.get(metric_id)
            if not metric_def:
                sheets_out.append(
                    {"ledger": ledger_key, "error": f"profile 里找不到指标 {metric_id}"}
                )
                continue
            if not metric_def.get("module"):
                sheets_out.append(
                    {"ledger": ledger_key, "error": f"指标 {metric_id} 没有 module 定义"}
                )
                continue

            if metric_id not in data_cache:
                try:
                    module_name = str(metric_def.get("module") or "")
                    schema = modules.module_schema(module_name)
                    if schema and schema.get("requires_llm"):
                        data_cache[metric_id] = {
                            "_error": f"「{metric_id}」需要调用大模型，不在试跑范围内"
                        }
                    else:
                        data_cache[metric_id] = modules.run_metric_preview(
                            name, metric_def, profile_config=cfg, **({"snapshot": snap} if snap else {})
                        )
                except Exception as exc:
                    if requires_real(cfg):
                        data_cache[metric_id] = {"_error": _describe_failure(exc)}
                    else:
                        fallback = mock_data.metric_preview(str(metric_def.get("module") or ""), metric_def)
                        data_cache[metric_id] = fallback
                        fallback_note[metric_id] = f"数据源不可达，以下为示例数据：{exc}"
            data = data_cache[metric_id]
            if isinstance(data, dict) and "_error" in data:
                sheets_out.append(
                    {"ledger": ledger_key, "metric": metric_id, "error": data["_error"]}
                )
                continue

            for i, sheet_spec in enumerate(spec.get("sheets") or []):
                if not isinstance(sheet_spec, dict):
                    continue
                try:
                    header, rows = preview_sheet(data, sheet_spec)
                except Exception as exc:
                    sheets_out.append(
                        {
                            "ledger": ledger_key,
                            "metric": metric_id,
                            "sheetIndex": i,
                            "error": f"取数失败: {exc}",
                        }
                    )
                    continue
                sheets_out.append(
                    {
                        "ledger": ledger_key,
                        "metric": metric_id,
                        "sheetIndex": i,
                        "sheetName": str(
                            sheet_spec.get("sheet_name") or sheet_spec.get("title") or ledger_key
                        ),
                        "header": header,
                        "rows": rows[:limit],
                        "totalRows": len(rows),
                        "truncated": len(rows) > limit,
                        **(
                            {"mock": True, "mockReason": fallback_note[metric_id]}
                            if metric_id in fallback_note
                            else {}
                        ),
                    }
                )

        return {"profile": name, "limit": limit, "sheets": sheets_out}

    @app.post("/api/chat/receipts", response_model=ChatReceiptAccepted)
    def record_chat_receipts(batch: ChatReceiptBatch) -> dict[str, Any]:
        for item in batch.events:
            logger.info(
                "chat_receipt event=%s source=frontend request_id=%s turn_id=%s proposal_id=%s step_id=%s draft_id=%s save_request_id=%s operation_id=%s outcome=%s",
                item.event, item.requestId, item.turnId, item.proposalId or "-", item.stepId or "-",
                item.draftId or "-", item.saveRequestId or "-", item.operationId or "-", item.outcome or "-",
            )
        return {"ok": True, "accepted": len(batch.events)}

    @app.post("/api/chat", response_model=responses.ChatResponse)
    def chat_completion(request: Request, req: ChatRequest) -> dict[str, Any]:
        """使用 conversationId 关联会话，返回完整回复、工具列表和模型信息。需要逐步接收提案时使用 /api/chat/stream。"""
        if req.maintenance is not None:
            raise HTTPException(400, "手动压缩仅通过流式对话入口执行")
        payload, model_turn = _chat_payload(req)
        trial_receipt = payload.pop("trialReceipt", None)
        trace = _request_trace(request)
        meta = _chat_trace_metadata(req, payload, trial_receipt)
        turn = trace.begin_chat(
            mode=meta["mode"], selection=meta["selection"], trial=meta["trial"],
            requested_model=meta["requested_model"], thinking=meta["thinking"], streaming=False,
        )
        _log_chat_start(trace, turn, meta)
        _require_strict_model_selection()
        chat_timeout = payload["timeoutSeconds"]
        trace_headers = {"X-Request-ID": trace.request_id, "X-DAT-Turn-ID": turn}

        try:
            with model_turn.authorize(payload):
                resp = httpx.post(
                    f"{_pi_sidecar_url()}/chat",
                    json=payload,
                    headers=trace_headers,
                    timeout=chat_timeout + 10,
                )
        except httpx.ConnectError as exc:
            trace.mark_business_error("upstream", "sidecar_unreachable")
            raise HTTPException(
                503,
                f"AI 对话服务没有启动，暂时不能对话。{_SIDECAR_DOWN_HINT}",
            ) from exc
        except httpx.TimeoutException as exc:
            trace.mark_business_error("upstream", "upstream_timeout")
            raise HTTPException(
                504, f"对话超时（模型超过 {int(chat_timeout)} 秒没回）"
            ) from exc

        if resp.status_code >= 400:
            trace.mark_business_error("upstream", f"sidecar_http_{resp.status_code}")
            raise HTTPException(502, model_turn.error or _chat_service_error(resp))

        data = resp.json()
        trace.complete_chat_response(data)
        out = {
            "content": data.get("content", ""),
            "model": data.get("model"),
            "thinking_level": data.get("thinking_level"),
            "toolsUsed": data.get("toolsUsed", []),
            "conversationId": req.conversationId,
        }
        if data.get("model_fallback"):
            out["model_fallback"] = True
            out["requested_model"] = data.get("requested_model")
        if trial_receipt is not None:
            out["trialReceipt"] = trial_receipt
        try:
            chat_store.append_user(req.conversationId, req.text, scope=req.profile or "", turn=turn,
                                   sensitive=bool((req.context or {}).get("trialId")))
            chat_store.record_reply(
                req.conversationId, data, scope=req.profile or "", turn=turn, trial_receipt=trial_receipt,
            )
        except OSError:
            logger.warning("chat history unavailable turn=%s", turn)
        return out

    @app.post(
        "/api/chat/stream",
        response_class=StreamingResponse,
        responses={200: {"content": {"application/x-ndjson": {"schema": {"type": "string"}}}}},
    )
    def chat_stream(request: Request, req: ChatRequest) -> StreamingResponse:
        """逐行返回 NDJSON 工具事件、草稿提案和回复增量。收到 done=true 才表示回复完成。响应建立后仍可能返回 error 事件。"""
        payload, model_turn = _chat_payload(req)
        trial_receipt = payload.pop("trialReceipt", None)
        trace = _request_trace(request)
        meta = _chat_trace_metadata(req, payload, trial_receipt)
        turn = trace.begin_chat(
            mode=meta["mode"], selection=meta["selection"], trial=meta["trial"],
            requested_model=meta["requested_model"], thinking=meta["thinking"], streaming=True,
        )
        _log_chat_start(trace, turn, meta)
        _require_strict_model_selection()
        chat_timeout = payload["timeoutSeconds"]
        upstream = f"{_pi_sidecar_url()}/chat/stream"
        trace_headers = {"X-Request-ID": trace.request_id, "X-DAT-Turn-ID": turn}
        scope = req.profile or ""
        if req.maintenance is None:
            try:
                label = (req.context or {}).get("referenceLabel")
                chat_store.append_user(req.conversationId, req.text, scope=scope, turn=turn,
                                       referenceLabel=label[:240] if isinstance(label, str) else None,
                                       sensitive=bool((req.context or {}).get("trialId")))
            except OSError:
                logger.warning("chat history unavailable turn=%s", turn)

        async def relay():
            with model_turn.authorize(payload):
                async for chunk in stream_events():
                    yield chunk

        async def stream_events():
            """把 sidecar 的 NDJSON 一行一行转给浏览器。

            逐行转发而不是攒起来：攒起来就又变回「等完再给」，
            这条端点的全部意义就没了。

            断流自动重试一次（issue #540）：只在**还没转出任何一行**时才重试 ——
            已经吐给浏览器的内容不能撤，重试会让模型答两遍、工具跑两遍。
            """
            for attempt in (1, 2):
                if attempt > 1:
                    trace.add_retry()
                got_any = False
                try:
                    async with httpx.AsyncClient(timeout=chat_timeout + 10) as client, client.stream(
                        "POST", upstream, json=payload, headers=trace_headers
                    ) as resp:
                        if resp.status_code >= 400:
                            await resp.aread()
                            trace.mark_business_error("upstream", f"sidecar_http_{resp.status_code}")
                            yield json.dumps(
                                {"error": model_turn.error or _chat_service_error(resp)},
                                ensure_ascii=False,
                            ) + "\n"
                            return
                        async for line in resp.aiter_lines():
                            if line:
                                got_any = True
                                try:
                                    evt = json.loads(line)
                                except (ValueError, TypeError):
                                    evt = None
                                if (isinstance(evt, dict) and evt.get("error") and model_turn.error
                                        and evt.get("maintenance") != "compact"):
                                    evt["error"] = model_turn.error
                                    line = json.dumps(evt, ensure_ascii=False)
                                if isinstance(evt, dict) and evt.get("userStopped") is True:
                                    trace.mark_cancelled("user_stop")
                                    yield line + "\n"
                                    return
                                if isinstance(evt, dict) and evt.get("done"):
                                    if trial_receipt is not None:
                                        evt["trialReceipt"] = trial_receipt
                                        line = json.dumps(evt, ensure_ascii=False)
                                    if req.maintenance is None:
                                        try:
                                            chat_store.record_reply(
                                                req.conversationId, evt, scope=scope, turn=turn, trial_receipt=trial_receipt,
                                            )
                                        except OSError:
                                            logger.warning("chat history unavailable turn=%s", turn)
                                yield line + "\n"
                        return
                except asyncio.CancelledError:
                    trace.mark_cancelled()
                    raise
                except httpx.ConnectError:
                    if attempt == 1 and not got_any:
                        continue
                    trace.mark_business_error("upstream", "sidecar_unreachable")
                    yield json.dumps(
                        {"error": f"AI 对话服务没有启动，暂时不能对话。{_SIDECAR_DOWN_HINT}"},
                        ensure_ascii=False,
                    ) + "\n"
                    return
                except httpx.TimeoutException:
                    if attempt == 1 and not got_any:
                        continue
                    trace.mark_business_error("upstream", "upstream_timeout")
                    yield json.dumps(
                        {"error": f"对话超时（模型超过 {int(chat_timeout)} 秒没回）"},
                        ensure_ascii=False,
                    ) + "\n"
                    return
                except httpx.HTTPError:
                    if attempt == 1 and not got_any:
                        continue
                    trace.mark_business_error("transport", "stream_interrupted")
                    yield json.dumps(
                        {"error": "对话连接中断，请重试。"},
                        ensure_ascii=False,
                    ) + "\n"
                    return

        return StreamingResponse(
            relay(),
            media_type="application/x-ndjson",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                "X-Request-ID": trace.request_id,
                "X-DAT-Turn-ID": turn,
            },
        )

    @app.post("/api/chat/queue")
    def change_queue(request: ChatQueue) -> dict[str, bool]:
        try:
            res = httpx.post(f"{_pi_sidecar_url()}/chat/queue", json=request.model_dump(), timeout=8)
        except httpx.HTTPError as exc:
            raise HTTPException(503, "暂时无法核对消息队列，恢复连接后请先查看当前进度") from exc
        if res.status_code >= 400:
            raise HTTPException(res.status_code, _chat_service_error(res))
        return {"ok": True}

    @app.get("/api/chat/history")
    def chat_history(conversationId: str, profile: str | None = None) -> dict[str, Any]:
        """按会话回读对话记录（issue #536：刷新页面后前端恢复历史用）。

        行形状：{role: user, text, at} / {role: assistant, content, model?, ...meta?, at}。
        会话不存在返回空列表（不报错——首次打开就是没有历史）。
        """
        from terminator import chat_history as _chat_history

        try:
            rows = _chat_history.read_history(conversationId)
            if profile is not None:
                rows = [row for row in rows if row.get("scope", profile) == profile]
        except _chat_history.ChatHistoryError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"conversationId": conversationId, "messages": rows}


    details = TableDetails(_operation_version)

    @app.post("/api/reports/table-details")
    def table_details(req: DetailRequest, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return details.fetch(req)

    @app.exception_handler(PreviewCancelled)
    async def preview_conflict(request: Request, exc: PreviewCancelled):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.delete("/api/metrics/preview", response_model=bool)
    async def cancel_metric_preview(
        profile: str, x_dat_preview_key: str = Header(pattern=r"^[a-f0-9]{32}$"),
    ) -> bool:
        return preview_progress.cancel(PROFILES_DIR / profile, x_dat_preview_key, trial=True)

    @app.delete("/api/reports/preview", response_model=bool)
    async def cancel_report_preview(
        profile: str, x_dat_preview_key: str = Header(pattern=r"^[a-f0-9]{32}$"),
    ) -> bool:
        return preview_progress.cancel(PROFILES_DIR / profile, x_dat_preview_key, trial=False)

    @app.get("/api/reports/preview-progress", response_model=PreviewProgressResponse | None)
    async def read_preview_progress(
        profile: str, response: Response, x_dat_preview_key: str = Header(pattern=r"^[a-f0-9]{32}$"),
    ) -> dict[str, str | int] | None:
        response.headers["Cache-Control"] = "no-store"
        return preview_progress.read(PROFILES_DIR / profile, x_dat_preview_key)

    @app.get("/api/reports/preview", response_model=ReportPreviewResponse)
    def report_preview(
        request: Request,
        profile: str = "mock_library",
        mock: bool = False,
        refresh: bool = False,
        structure: bool = False,
        reuse: bool = False,
        x_dat_preview_key: str | None = Header(default=None, pattern=r"^[a-f0-9]{32}$"),
    ) -> dict[str, Any]:
        """返回报告结构和预览块。

        structure=true 只读配置，不执行指标。可提供版式示意的块带 sample=true，
        其余未计算的块 data 为空。mock=true 优先，整份响应使用示例数据。
        默认模式返回指标结果或带 mock 标记的回退数据。reuse=true 只允许复用
        验证过且仍匹配分析输入的真实数据，绝不启动计算。
        """
        request_mock_flag = mock
        structure_only = structure and not mock
        target = PROFILES_DIR / profile
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {profile}")
        try:
            cfg = load_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        strict = requires_real(cfg)
        source_revision, analysis_revision = _preview_versions(target, cfg["data"])
        is_local = local(cfg["data"])
        info = source_info(target, cfg["data"]) if is_local else None
        snap = None
        if is_local:
            if not structure_only and not request_mock_flag:
                try:
                    snap = dataset.current(target, cfg["data"])
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
                if info["version"] != snap.version:
                    raise HTTPException(409, "本地数据正在更新，请重新取数")
        spec = load_report_spec(str(target))
        render = cfg.get("render") or {}
        templates = render.get("content_templates") or {}
        section_cfg = templates.get("sections") or {}

        def cached_result():
            return preview_cache.get_cached(target, fingerprint=analysis_revision)

        def reuse_cached(results: dict[str, Any], fallback: bool):
            reason = "上次真实分析失败，这份是缓存下来的示例数据（一分钟内有效）" if fallback else None
            return results, fallback, reason

        preview_reused = False
        if mock_data.story_matches(cfg, profile):
            metric_results = mock_data.profile_metrics(cfg, profile_name=profile)
            is_mock, mock_reason = True, "方案自带的虚构数据，不读取外部数据源"
        elif structure_only:
            # A saved layout may reuse a matching successful result, but cannot start a query.
            cached, fallback = cached_result() if reuse else (None, False)
            preview_reused = cached is not None and not fallback
            metric_results = cached if preview_reused else (
                {} if strict else mock_data.profile_metrics(cfg, profile_name=profile))
            is_mock, mock_reason = False, None
        elif request_mock_flag:
            metric_results = mock_data.profile_metrics(cfg, profile_name=profile)
            is_mock, mock_reason = True, "请求显式要求 mock（?mock=true）"
        else:
            cached, fallback = (None, False) if refresh else cached_result()
            if cached is not None:
                metric_results, is_mock, mock_reason = reuse_cached(cached, fallback)
            else:
                with (
                    preview_cache.computation_slot(target) as acquired,
                    preview_progress.observe(target, x_dat_preview_key if acquired else None, request=request) as progress,
                ):
                    if not acquired:
                        # Only say this authorized profile is busy; never expose another request or result.
                        raise HTTPException(409, {"code": "preview_in_progress", "message": "本方案已有取数请求，请稍后重试"})
                    if refresh:
                        preview_cache.clear(target)
                    else:
                        # A competing preview may have finished between the first lookup and the claim.
                        cached, fallback = cached_result()
                    if cached is not None:
                        metric_results, is_mock, mock_reason = reuse_cached(cached, fallback)
                    elif not (is_local or modules.es_reachable(cfg)):
                        if strict:
                            raise HTTPException(503, "Elasticsearch 无法连接，未执行真实分析")
                        metric_results = mock_data.profile_metrics(cfg, profile_name=profile)
                        is_mock, mock_reason = True, "Elasticsearch 连不上，无法取真实数据"
                        preview_cache.put(target, metric_results, fallback=True, fingerprint=analysis_revision)
                    else:
                        try:
                            # Keep preview distinct from a formal run: no model analysis.
                            options: dict[str, Any] = {"snapshot": snap} if snap else {}
                            if progress is not None:
                                options["on_progress"] = progress
                            metric_results = modules.analyze_profile(str(target), skip_llm=True, **options)
                            if progress:
                                progress("done", 1, 1, "取数完成")
                            is_mock, mock_reason = False, None
                        except PreviewCancelled as exc:
                            logger.info("Canvas preview stopped at progress checkpoint")
                            raise HTTPException(409, str(exc)) from exc
                        except Exception as exc:  # noqa: BLE001
                            if strict:
                                raise HTTPException(400, f"真实分析失败：{_describe_failure(exc)}") from exc
                            metric_results = mock_data.profile_metrics(cfg, profile_name=profile)
                            is_mock, mock_reason = True, _describe_failure(exc)
                            logger.warning(
                                "reports/preview profile=%s 真实分析失败，已降级为 mock：%s",
                                profile, mock_reason,
                            )
                            preview_cache.put(target, metric_results, fallback=True, fingerprint=analysis_revision)
                        else:
                            if (source_revision, analysis_revision) != _preview_versions(target, cfg["data"]):
                                raise HTTPException(409, "数据或配置已更新，请重新取数")
                            preview_cache.put(target, metric_results, fingerprint=analysis_revision)

        def build_block_entry(block: dict[str, Any]) -> dict[str, Any]:
            btype = str(block.get("type", "table"))
            metric_id = str(block.get("metric") or "")
            if btype == "row":
                children = [build_block_entry(child) for child in block.get("blocks") or [] if isinstance(child, dict)]
                entry = {
                    "type": btype,
                    "metric": "",
                    "config": {
                        "ratios": block.get("ratios") or [],
                        "blocks": list(block.get("blocks") or []),
                    },
                    "data": {"children": children},
                }
                if any(child.get("sample") for child in children):
                    entry["sample"] = True
                return entry
            data = metric_results.get(metric_id) if metric_id else None
            if is_mock and data is None and metric_id:
                data = mock_data.metric_by_id(metric_id,profile_name=profile)
            if structure_only and not preview_reused and data is None and metric_id and not strict:
                data = mock_data.metric_by_id(metric_id,profile_name=profile)
            is_sample = structure_only and not preview_reused and data is not None
            entry = {
                "type": btype,
                "metric": metric_id,
                "config": {k: v for k, v in block.items() if k not in ("metric",)},
                "data": data,
            }
            if btype == "table" and block.get("province_column") and isinstance(data, dict):
                from terminator.render.table_provinces import with_lookup

                entry["data"] = with_lookup(data, block, metric_results.get(block["province_column"]["metric"]) or {})
            if btype == "enum":
                from terminator.render.table_section import _enum

                entry["data"] = {**(data or {}), "_enumText": _enum(data or {}, block)[0]}
            if btype == "scope":
                from terminator.render.table_section import scope_preview

                resolved = scope_preview(block, data or {}, metric_results, templates)
                entry["data"] = {**(data or {}), "_scopePreview": resolved}
                if structure_only and not preview_reused and not strict and resolved["values"]:
                    entry["sample"] = True
            if btype == "table" and is_local and not is_mock and (not structure_only or preview_reused) and isinstance(data, dict):
                option = details.describe(target, cfg, block, data, source_revision)
                if option:
                    entry["data"] = {**entry["data"], "_tableDetail": option}
            if is_sample:
                entry["sample"] = True
            return entry

        from terminator.render.chapter_overview import overview_values

        chapter_overviews = templates.get("chapter_overviews") or {}
        values = overview_values(metric_results) if not is_mock and (not structure_only or preview_reused) else {}
        chapters = []
        for ch in spec.chapters:
            sections = []
            for sec in ch.sections:
                sec_conf = section_cfg.get(sec.id) or {}
                blocks = [build_block_entry(block) for block in sec_conf.get("blocks") or [] if isinstance(block, dict)]
                sections.append(
                    {
                        "id": sec.id,
                        "title": sec.title,
                        "headingTitle": sec.heading_title,
                        "legacyTitle": sec.legacy_title,
                        "renderer": sec.renderer,
                        "metrics": list(sec.metrics),
                        "intro": sec_conf.get("intro") or "",
                        "findings": sec_conf.get("findings") or None,
                        "blocks": blocks,
                    }
                )
            overview = chapter_overviews.get(ch.id)
            chapters.append(
                {
                    "id": ch.id,
                    "number": ch.number,
                    "title": ch.title,
                    "headingTitle": ch.heading_title,
                    "legacyTitle": ch.legacy_title,
                    "summary": (templates.get("chapter_summaries") or {}).get(ch.id),
                    "guide": (templates.get("chapter_guides") or {}).get(ch.id, ""),
                    "overview": overview if isinstance(overview, str) else "",
                    "sections": sections,
                }
            )

        if (source_revision, analysis_revision) != _preview_versions(target, cfg["data"]):
            raise HTTPException(409, "数据或配置已更新，请重新取数")
        return {
            "profile": profile,
            "mock": is_mock,
            "dataset": info,
            "sourceRevision": source_revision,
            "previewReused": preview_reused,
            # 为什么是 mock —— 前端拿它显示提示，用户不必靠运气判断数据真假。
            # 真实分析成功时这里是 None，前端就没有任何理由弹提示。
            "mock_reason": None if not is_mock else mock_reason,
            "title": _report_display_title(cfg, profile),
            "outputs": (cfg.get("report") or {}).get("outputs") or {},
            "theme": render.get("theme") or {},
            "columnNotes": render.get("column_notes") or {},
            "overviewValues": values,
            "chapters": chapters,
        }


    @app.post("/api/reports/run", response_model=ReportRunResponse)
    def run_report(req: ReportRunRequest) -> dict[str, Any]:
        return schedule_report(req)

    def schedule_report(req: ReportRunRequest, operation: str | None = None) -> dict[str, Any]:
        target = PROFILES_DIR / req.profile
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {req.profile}")
        import uuid

        job_id = operation[:12] if operation else uuid.uuid4().hex[:12]
        source = read_profile(str(target))["data"]
        if local(source) and not dataset.versions(target, source):
            raise HTTPException(400, "请先导入本地数据，再生成正式报告")
        with _jobs_lock:
            if job_id in _jobs or any(
                j["profile"] == req.profile and j["status"] in ("queued", "running")
                and (operation or j.get("operationId")) for j in _jobs.values()
            ):
                raise HTTPException(409, "该方案已有任务，请查看进度")
            _jobs[job_id] = {
                "operationId": operation,
                "id": job_id,
                "profile": req.profile,
                "status": "queued",
                "progress": 0,
                "logs": [],
                "outputs": [],
                "error": None,
                "createdAt": time.time(),
                "finishedAt": None,
                "configStamp": _profile_config_snapshot(str(target)),
            }
        def run_once():
            try:
                _run_report_job(job_id, str(target), req.startDate, req.endDate)
            finally:
                if operation:
                    with _jobs_lock:
                        job = _jobs[job_id]
                        finished = job["status"] == "done"
                        result = {"jobId": job_id, "outputs": len(job["outputs"]), "mock": job.get("mock", False)}
                    receipts.change(operation, "done" if finished else "failed", result, "running")

        try:
            _execd.submit(run_once)
        except Exception:
            with _jobs_lock:
                _jobs.pop(job_id, None)
            raise
        return {"jobId": job_id}

    @app.get("/api/reports/latest", response_model=ReportLatestResponse)
    def get_latest_report(profile: str) -> dict[str, Any]:
        """查询当前进程中指定方案最近一次成功生成的报告及文件列表。未找到时返回 404。"""
        with _jobs_lock:
            candidates = [
                dict(job)
                for job in _jobs.values()
                if job.get("profile") == profile
                and job.get("status") == "done"
                and job.get("outputs")
            ]
        if not candidates:
            raise HTTPException(404, "这个 profile 还没有完成的成品")
        job = max(candidates, key=lambda item: item.get("finishedAt") or 0)
        stale, stale_reason = _job_staleness(job)
        return {
            "id": job["id"],
            "profile": job["profile"],
            "finishedAt": job.get("finishedAt"),
            "stale": stale,
            "staleReason": stale_reason,
            "outputs": [
                {"name": item["name"], "size": item["size"]}
                for item in job.get("outputs") or []
            ],
        }

    @app.get("/api/reports/history", response_model=ReportHistoryResponse)
    def get_report_history(profile: str | None = None) -> dict[str, Any]:
        """扫描磁盘上的历史报告，包含命令行生成的产物。可按方案筛选，不执行分析或修改文件。"""
        from terminator.report_history import scan_history

        return {"entries": scan_history(REPO_ROOT / "outputs", profile=profile)}

    @app.get("/api/profiles/{name}/source-check", response_model=responses.SourceCheck)
    def check_profile_source(name: str, includeStats: bool = False) -> dict[str, Any]:
        """检查数据源可达性、索引、必填字段和可能调用模型的指标。标题使用报告期时可聚合日期边界。includeStats 可选计数并估计耗时，不读取明细、不调用模型。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        from terminator.api.modules import es_reachable
        from terminator.config.profile import read_profile

        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        data_cfg = cfg.get("data") or {}
        index_name = str(data_cfg.get("es_index") or "")
        required = [str(x) for x in (data_cfg.get("required_fields") or [])]
        types = data_cfg.get("field_types") or {}
        types_declared = bool(types)
        missing = [f for f in required if types_declared and f not in types]

        is_local = local(data_cfg)
        info = source_info(target, data_cfg) if is_local else None
        story = mock_data.story_matches(cfg, name)
        reachable = story or is_local or es_reachable(cfg)
        index_exists: bool | None = None
        period = "2026 年 1–6 月 · 内置虚构数据" if story else ""
        matched = None
        if is_local:
            index_exists = bool(info["version"])
            if includeStats and index_exists:
                from terminator.analysis.portable.duckdb import execute

                snap = dataset.current(target, data_cfg)
                if snap.version != info["version"]:
                    raise HTTPException(409, "本地数据正在更新，请重新核对")
                spec = AnalysisSpec(measures=[Measure(key="records", op="count")])
                try:
                    matched = execute(bind(spec, {"data_profile": data_cfg}), "source_check", snap)["total"]
                except ValueError as exc:
                    raise HTTPException(400, f"本地数据范围无法核对：{exc}") from exc
        elif not story and reachable and index_name:
            from terminator.data.es_client import create_es_client

            try:
                with create_es_client() as es:
                    index_exists = bool(es.options(request_timeout=0.6, max_retries=0).indices.exists(index=index_name))
                    if index_exists and includeStats and requires_real(cfg):
                        from terminator.analysis.portable.elasticsearch import ElasticAnalysis

                        spec = AnalysisSpec(measures=[Measure(key="records", op="count")])
                        query = bind(spec, {"data_profile": data_cfg})
                        with ElasticAnalysis(es.options(request_timeout=3, max_retries=0), index_name) as session:
                            matched = session.execute(query, "source_check")["total"]
                    elif index_exists and includeStats:
                        try:
                            from terminator.data.query_scope import query_context

                            query = query_context(None, None, data_cfg, index_name)["query"]
                            counts = es.options(request_timeout=2, max_retries=0).count(index=index_name, query=query)
                            if not counts.get("_shards", {}).get("failed") and not counts.get("terminated_early"):
                                matched = int(counts["count"])
                        except Exception as exc:
                            logger.warning("匹配记录数暂不可用 profile=%s (%s)", name, type(exc).__name__)
                    if index_exists and not data_cfg.get("row_filters") and "{report_period}" in str((cfg.get("report") or {}).get("title")):
                        try:
                            from terminator.api.report_period import estimate_period

                            period = estimate_period(cfg, str(target), es)
                        except Exception as exc:
                            logger.warning("报告期暂不可用 profile=%s (%s)", name, type(exc).__name__)
            except Exception:
                index_exists = None

        llm_metrics: list[str] = []
        for item in ((cfg.get("metrics") or {}).get("metrics") or []):
            if not isinstance(item, dict):
                continue
            try:
                if modules.metric_uses_llm(item):
                    llm_metrics.append(str(item.get("id") or item["module"]))
            except (ValueError, TypeError, AttributeError):
                continue
        llm_model: str | None = None
        if llm_metrics:
            try:
                from terminator.config.settings import get_settings

                llm_model = str(get_settings().llm_model or "") or None
            except Exception:
                llm_model = None

        stats = {}
        if includeStats:
            from statistics import median
            from terminator.report_timing import measured_durations, useful_timing_range

            with _jobs_lock:
                live_jobs = [dict(j) for j in _jobs.values() if j.get("profile") == name and j.get("status") == "done"]
            try:
                completed = measured_durations(REPO_ROOT / "outputs", name, _report_timing_scope(target), live_jobs)
            except (OSError, ValueError, RuntimeError):
                completed = []
            stats = {
                "matchedRows": matched,
                "estimatedSeconds": max(1, round(median(completed))) if completed else None,
                "timingSamples": len(completed),
                "timingRangeSeconds": useful_timing_range(completed),
            }

        return {
            "ok": True,
            "engine": engine_of(data_cfg),
            **({"dataset": info} if info else {}),
            **stats,
            "profile": name,
            "index": index_name,
            "reachable": reachable,
            "indexExists": index_exists,
            "reportPeriod": period,
            "requiredFields": required,
            "missingFields": missing,
            "typesDeclared": types_declared,
            "llmMetrics": llm_metrics,
            "llmModel": llm_model,
        }

    @app.post("/api/metrics/plan-check", response_model=responses.MetricPlanCheck)
    def check_metric_plan(req: dict[str, Any]) -> dict[str, Any]:
        """校验 metrics 中的模块、参数和依赖关系，返回执行顺序与诊断信息。提供 fields 时检查字段名，另传 fieldTypes 时检查已知字段的类型冲突。"""
        from terminator.api.metric_plan import validate_metric_plan

        metrics = req.get("metrics")
        fields = req.get("fields")
        if fields is not None and not isinstance(fields, list):
            raise HTTPException(400, "fields 必须是数组或省略")
        field_types = req.get("fieldTypes")
        if field_types is not None and not isinstance(field_types, dict):
            raise HTTPException(400, "fieldTypes 必须是对象或省略")
        return validate_metric_plan(metrics, fields, field_types)

    @app.get("/api/profiles/{name}/metric-check")
    def check_profile_metrics(name: str) -> dict[str, Any]:
        """检查报告引用的指标、上游依赖和索引字段。只读配置与映射元数据，不执行指标或模型推理。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        from terminator.api.metric_check import check_profile as _check

        try:
            return _check(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            logger.warning(f"metric-check 失败：{exc}")
            return {
                "ok": False,
                "checked": {},
                "findings": [
                    {
                        "kind": "check_failed",
                        "severity": "info",
                        "target": name,
                        "message": f"预检没跑成：{exc}",
                        "fix": "这是预检自身的问题，不影响能不能跑；直接运行看日志",
                    }
                ],
            }

    @app.get("/api/reports/jobs")
    def list_jobs(profile: str, limit: int = 5) -> dict[str, Any]:
        """按创建时间倒序列出指定方案在当前进程中的任务摘要。limit 默认为 5，限制在 1 至 20 之间。outputs 为产物数量。"""
        if not profile.strip():
            raise HTTPException(400, "profile 不能为空")
        capped = max(1, min(int(limit), 20))
        with _jobs_lock:
            items = [
                {
                    "id": job["id"],
                    "profile": job.get("profile"),
                    "status": job.get("status"),
                    "progress": job.get("progress", 0),
                    "createdAt": job.get("createdAt"),
                    "finishedAt": job.get("finishedAt"),
                    "outputs": len(job.get("outputs") or []),
                    "error": job.get("error"),
                }
                for job in _jobs.values()
                if job.get("profile") == profile
            ]
        items.sort(key=lambda item: item.get("createdAt") or 0, reverse=True)
        return {"ok": True, "jobs": items[:capped]}

    @app.get("/api/reports/jobs/{job_id}", response_model=responses.ReportJob)
    def get_job(job_id: str) -> dict[str, Any]:
        with _jobs_lock:
            job = _jobs.get(job_id)
            if job:
                job = dict(job)
        if not job:
            raise HTTPException(404, "job 不存在")
        stale, stale_reason = _job_staleness(job)
        job.pop("configStamp", None)
        job.pop("timing", None)
        return {**job, "stale": stale, "staleReason": stale_reason}

    @app.get(
        "/api/reports/jobs/{job_id}/files/{filename}",
        response_class=FileResponse,
        responses={200: {"content": {"*/*": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    def get_job_file(job_id: str, filename: str, inline: bool = False) -> FileResponse:
        """按任务标识和文件名取回产物。默认作为附件下载，inline=true 时供浏览器内嵌预览。"""
        path = job_file_path(job_id, filename)
        return FileResponse(path, filename=filename, content_disposition_type="inline" if inline else "attachment")

    def job_file_path(job_id: str, filename: str) -> Path:
        with _jobs_lock:
            job = _jobs.get(job_id)
        if not job:
            raise HTTPException(404, "job 不存在")
        for item in job.get("outputs") or []:
            if item.get("name") == filename:
                path = Path(item["path"])
                if path.is_file():
                    return path
        raise HTTPException(404, "文件不存在")

    @app.get("/api/reports/jobs/{job_id}/sheets", response_model=WorkbookPreview)
    def get_job_sheet(job_id: str, filename: str, sheet: int = 0) -> WorkbookPreview:
        return preview_workbook(job_file_path(job_id, filename), sheet)

    @app.get("/api/reports/history/{name}/list", response_model=HistoryFilesResponse)
    def list_history_files(name: str) -> dict[str, Any]:
        """列出指定历史报告的可展示文件及相对路径。"""
        from terminator.report_history import list_files

        base = (REPO_ROOT / "outputs").resolve()
        target_dir = (base / name).resolve()
        if base not in target_dir.parents or not target_dir.is_dir():
            raise HTTPException(404, "产物目录不存在")
        return {"name": target_dir.name, "files": list_files(target_dir)}

    def history_profile(raw: str) -> str:
        name = raw.strip()
        path = PROFILES_DIR / name
        if not name or name.startswith(".") or path.name != name or path.resolve().parent != PROFILES_DIR.resolve():
            raise HTTPException(400, "请从方案列表选择归属")
        try:
            read_profile(str(path))
        except (ProfileError, OSError, ValueError) as exc:
            raise HTTPException(400, f"方案不存在或无法读取: {name}") from exc
        return name

    @app.get("/api/reports/history/import-candidates", response_model=HistoryImportCandidatesResponse)
    def list_history_import_candidates() -> dict[str, Any]:
        """#48：列出允许导入目录下可选的报告目录，替代手填服务器绝对路径。

        只扫「允许的导入目录」本身和它下一层子目录 —— 和 `import_history_report`
        的校验同一张允许表（`_import_roots`）。带可识别产物（markdown/html/docx/ledger
        任一子目录）的目录才列出，并标出名字与大致时间，供前端直接选择。
        """
        from terminator.report_history import FORMAT_DIRS, describe_report_dir

        candidates: list[dict[str, Any]] = []
        seen: set[str] = set()
        for root in _import_roots():
            base = root.resolve()
            if not base.is_dir():
                continue
            dirs = [base] + sorted(p for p in base.iterdir() if p.is_dir())
            for item in dirs:
                try:
                    resolved = item.resolve()
                except OSError:
                    continue
                if not resolved.is_dir() or str(resolved) in seen:
                    continue
                if not any((resolved / name).is_dir() for name in FORMAT_DIRS):
                    continue
                seen.add(str(resolved))
                info = describe_report_dir(resolved)
                candidates.append({
                    "path": str(resolved),
                    "name": resolved.name,
                    "formats": info.get("formats") or [],
                    "generated_at": info.get("generated_at") or "",
                    "title": info.get("title") or "",
                    "profile": info.get("profile"),
                })
        candidates.sort(key=lambda item: str(item.get("generated_at") or ""), reverse=True)
        return {
            "candidates": candidates,
            "roots": [str(root.resolve()) for root in _import_roots()],
        }

    @app.post("/api/reports/history/import", response_model=HistoryEntryModel)
    def import_history_report(req: HistoryImportRequest) -> dict[str, Any]:
        """从项目 import 目录或 TERMINATOR_IMPORT_ROOTS 指定的目录复制历史报告。重名时默认返回 409，on_conflict=rename 时自动追加序号，不覆盖已有报告。"""
        from terminator.report_history import import_report_dir

        raw = (req.source or "").strip()
        if not raw:
            raise HTTPException(400, "source 不能为空")

        src = Path(raw).expanduser()
        if not src.is_absolute():
            raise HTTPException(400, "source 必须是绝对路径")
        src = src.resolve()
        if not src.is_dir():
            raise HTTPException(404, f"来源目录不存在: {raw}")

        allowed = [root.resolve() for root in _import_roots()]
        if not any(src == root or root in src.parents for root in allowed):
            raise HTTPException(
                400,
                "来源必须在允许的导入目录下：" + "、".join(str(r) for r in allowed),
            )

        profile = history_profile(req.profile) if req.profile and req.profile.strip() else None

        try:
            return import_report_dir(
                src,
                REPO_ROOT / "outputs",
                profile=profile,
                title=(req.title or "").strip(),
                on_conflict=req.on_conflict,
            )
        except FileExistsError as exc:
            raise HTTPException(409, str(exc)) from None
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from None

    @app.post("/api/reports/history/{name}/adopt", response_model=HistoryEntryModel)
    def adopt_history_report(name: str, req: HistoryAdoptRequest) -> dict[str, Any]:
        """为未登记归属的报告创建清单。已有清单时返回 409，不覆盖原件。"""
        from terminator.report_history import adopt_report_dir

        base = (REPO_ROOT / "outputs").resolve()
        target_dir = (base / name).resolve()
        if base not in target_dir.parents or not target_dir.is_dir():
            raise HTTPException(404, "产物目录不存在")

        wanted = history_profile(req.profile)
        try:
            return adopt_report_dir(target_dir, profile=wanted, title=req.title.strip())
        except FileExistsError:
            raise HTTPException(409, "已有清单，请重新查询归属或检查清单是否损坏") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get(
        "/api/reports/history/{name}/files",
        response_class=FileResponse,
        responses={200: {"content": {"*/*": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    def get_history_file(name: str, path: str, inline: bool = False) -> FileResponse:
        """按报告目录名和相对路径 path 取回文件。解析后的文件必须位于该报告目录内。"""
        candidate = history_file_path(name, path)
        return FileResponse(
            candidate,
            filename=candidate.name,
            content_disposition_type="inline" if inline else "attachment",
        )

    def history_file_path(name: str, path: str) -> Path:
        base = (REPO_ROOT / "outputs").resolve()
        target_dir = (base / name).resolve()
        if base not in target_dir.parents or not target_dir.is_dir():
            raise HTTPException(404, "产物目录不存在")
        candidate = (target_dir / path).resolve()
        if target_dir not in candidate.parents and candidate != target_dir:
            raise HTTPException(400, "路径不合法")
        if not candidate.is_file():
            raise HTTPException(404, "文件不存在")
        return candidate

    @app.get("/api/reports/history/{name}/sheets", response_model=WorkbookPreview)
    def get_history_sheet(name: str, path: str, sheet: int = 0) -> WorkbookPreview:
        return preview_workbook(history_file_path(name, path), sheet)


    @app.get("/api/settings", response_model=SettingsResponse, response_model_exclude_none=True)
    def get_settings() -> dict[str, Any]:
        """读取配置项、分组及当前进程的生效值。敏感项仅返回脱敏提示。"""
        from terminator.config.settings import get_settings as _live_settings

        live = _live_settings()
        return {
            "settings": yaml_io.read_env_masked(),
            "groups": yaml_io.ENV_GROUPS,
            "effective": {
                "LLM_BASE_URL": yaml_io.safe_endpoint(live.llm_base_url),
                "LLM_MODEL": live.llm_model,
                "LLM_PROTOCOL": live.llm_protocol,
                "LLM_AUTH_TYPE": live.llm_auth_type,
                "LLM_REASONING_EFFORT": live.llm_reasoning_effort or "",
                "LLM_TIMEOUT_SECONDS": live.llm_timeout_seconds,
                "LLM_CONTEXT_WINDOW": live.llm_context_window,
                "LLM_API_KEY": (
                    f"***（{len(live.llm_api_key)} 字符）" if live.llm_api_key else None
                ),
                "ES_URL": yaml_io.safe_endpoint(live.es_url),
                "ES_INDEX": live.es_index,
                "ES_VERIFY_CERTS": live.es_verify_certs,
            },
        }

    @app.put("/api/settings", response_model=responses.SettingsSaved)
    def put_settings(body: dict[str, Any]) -> dict[str, Any]:
        """校验 settings 后更新 .env 并重载当前 API 进程的配置及模型客户端。其他进程需单独重载。"""
        values = body.get("settings") or {}
        if not isinstance(values, dict):
            raise HTTPException(400, "settings 必须是对象")

        from terminator.config.settings import reload_settings
        from terminator.llm_client import reset_llm_client

        try:
            written = yaml_io.write_env(values)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(400, "配置文件写入失败，请检查目录权限和占用情况") from exc

        reload_settings()
        reset_llm_client()

        return {
            "ok": True,
            "written": written,
            "applied": sorted(values.keys()),
        }

    @app.post("/api/settings/test-connection", response_model=responses.ConnectionTest)
    def test_connection(body: dict[str, Any]) -> dict[str, Any]:
        """分别测试 Elasticsearch 和模型服务。可传入未保存的 settings 覆盖当前配置，测试不写盘或回显密钥。"""
        kind = str(body.get("kind") or "")
        overrides = body.get("settings") or {}
        if kind not in ("es", "model", "models"):
            raise HTTPException(400, "kind 只能是 es、model 或 models")
        if not isinstance(overrides, dict):
            raise HTTPException(400, "settings 必须是对象")

        from terminator.config.settings import get_settings

        live = get_settings()

        submitted = runtime_settings.env_changes(overrides)

        def pick(env_name: str, current: str | None) -> str | None:
            value = submitted.get(env_name, "").strip()
            return value or current

        started = time.perf_counter()

        if kind == "es":
            url = pick("ES_URL", live.es_url) or ""
            host, port = "", 0
            try:
                import socket
                from urllib.parse import urlparse

                parsed = urlparse(url)
                host = parsed.hostname or ""
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
                with socket.create_connection((host, port), timeout=0.6):
                    pass
            except Exception as exc:
                return {
                    "ok": False,
                    "kind": "es",
                    "message": f"连不上 Elasticsearch（{host}:{port}）：{type(exc).__name__}。确认服务已启动、地址和端口正确。",
                }
            return {
                "ok": True,
                "kind": "es",
                "message": f"Elasticsearch 可达（{host}:{port}）",
                "latency_ms": int((time.perf_counter() - started) * 1000),
            }

        candidate = model_service.candidate(live, submitted)
        client = model_service.configured(candidate, require_name=kind != "models")
        if kind == "models":
            models, message = model_service.available(client)
            return {"ok": bool(models), "kind": kind, "models": models, "message": message}
        try:
            answer = client.chat("ping", system_message="连通性测试，只回复两个字：正常")
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            models = model_service.available(client)[0] if status in (400, 404, 422) else []
            problem = model_service.connection_problem(status)
            if models and client.model not in models:
                problem = "当前列表中没有这个模型。请从下方选择，或向服务商核对模型名。"
            return {"ok": False, "kind": kind, "models": models, "message": problem}
        except Exception:
            return {"ok": False, "kind": kind, "message": model_service.connection_problem(502)}
        if not answer or not answer.strip():
            return {"ok": False, "kind": kind, "message": "模型未返回有效文字，请检查模型名和接口协议。"}
        message = f"模型可用（{client.model}）"
        if body.get("checkChat") is True:
            try:
                _require_strict_model_selection()
                model_turn = model_service.ModelTurn(candidate)
                probe = model_turn.selection()
                with model_turn.authorize(probe):
                    response = httpx.post(f"{_pi_sidecar_url()}/check-model", json=probe, timeout=model_turn.timeout + 2)
                if response.status_code != 200 or response.json().get("model") != client.model:
                    raise HTTPException(502, model_turn.error or _chat_service_error(response))
            except HTTPException as exc:
                return {"ok": False, "kind": kind, "message": f"报告连接成功，AI 对话未通过。{exc.detail}"}
            except (httpx.HTTPError, ValueError):
                return {"ok": False, "kind": kind, "message": "报告连接成功，AI 对话服务未响应，请检查服务状态。"}
            message = f"报告和 AI 对话均已连通（{client.model}）"
        return {
            "ok": True, "kind": kind, "message": message,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }

    @app.get("/api/health", response_model=HealthResponse)
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "version": __version__,
            "repo": str(REPO_ROOT),
            "profiles": PROFILES_DIR.is_dir(),
        }

    def prepare_action(spec: operations.Spec, file: UploadFile | None) -> Path:
        target = operations.target_for(PROFILES_DIR, spec.profile)
        if _operation_version(target) != spec.revision:
            raise HTTPException(409, "方案或运行配置已变化，请重新读取后再确认")
        with _jobs_lock:
            if any(j["profile"] == spec.profile and j["status"] in ("queued", "running")
                   for j in _jobs.values()):
                raise HTTPException(409, "当前方案正在生成报告，请先核对任务进度")
        if isinstance(spec, operations.ImportRows):
            from terminator.api.header_map import apply
            try:
                data = read_profile(str(target)).get("data") or {}
                headers = list(spec.mapping)
                if spec.filename.lower().endswith(".zip") != bool(spec.archiveToken):
                    raise ValueError("ZIP 需要有效的压缩包预检，请重新选择文件")
                if spec.archiveToken:
                    archive = receipts.archives.get(spec.archiveToken, spec.archive_binding)
                    headers = archive.headers
                    if set(headers) != set(spec.mapping):
                        raise ValueError("ZIP 表头与预检不一致，请重新检查映射")
                if file is not None:
                    _, lower = _check_import_file(file)
                    headers, *_ = _read_header_and_rows(file.file, lower, sample=0)
                    file.file.seek(0)
                    if set(headers) != set(spec.mapping) or len(headers) != len(set(headers)):
                        raise ValueError("表头发生变化或有重复，请重新检查映射")
                apply(spec.mapping, headers, data)
                if set(data.get("required_fields") or []) - set(spec.mapping.values()):
                    raise ValueError("仍有必填字段未映射，请重新检查")
            except (ValueError, ProfileError) as exc:
                raise HTTPException(400, str(exc)) from exc
        return target

    def execute_action(spec: operations.Spec, file: UploadFile | None, op: str) -> dict:
        if isinstance(spec, operations.Generate):
            return schedule_report(ReportRunRequest(profile=spec.profile), op)
        if isinstance(spec, operations.ImportRows):
            if spec.archiveToken:
                try:
                    archive = receipts.archives.get(spec.archiveToken, spec.archive_binding, take=True)
                except ValueError as exc:
                    raise HTTPException(409, str(exc)) from exc
                stats = import_archive_data(PROFILES_DIR / spec.profile, spec.filename, archive,
                                            spec.recreate, spec.mapping, revision=spec.revision)
            elif file is not None:
                stats = import_upload(spec.profile, file, spec.recreate, json.dumps(spec.mapping), spec.revision)
            else:
                raise HTTPException(400, "缺少待导入的文件")
            return {k: stats[k] for k in ("total", "success", "failed", "recreated", "index",
                                         "conversionIssues", "fieldsRecognized", "archive", "dataset") if k in stats}
        if isinstance(spec, operations.SaveBody):
            return {"written": put_profile(spec.profile, spec.parts)["written"]}
        if isinstance(spec, operations.SaveLedgers):
            report = put_ledgers(spec.profile, {"ledgers": spec.ledgers, "replace": True})
            return {"count": report["count"]}
        raise HTTPException(400, "不支持此操作")

    app.include_router(receipts.router(prepare_action, execute_action))
    return app


def _build_mock_report_data(profile_path: str):
    from terminator.analysis.normalize import normalize_aggregations

    cfg = load_profile(profile_path)
    metric_results = mock_data.profile_metrics(cfg,profile_name=Path(profile_path).name)
    by_chapter = load_metric_requirements(profile_path).by_chapter
    return normalize_aggregations(metric_results, by_chapter)


def _render_with_report_data(
    report_data, output_dir: Path, profile_path: str, on_progress
) -> dict[str, Path]:
    from terminator.config.settings import get_settings
    from terminator.llm_client import OpenAICompatibleClient
    from terminator.narrative.builder import generate_narratives
    from terminator.render.html_report import render_all_html
    from terminator.render.markdown import render_all_markdown
    from terminator.render.xlsx_ledger import render_all_ledger

    settings = get_settings()
    llm = OpenAICompatibleClient(settings)
    on_progress("narrative")
    narratives = generate_narratives(report_data, profile_path, llm if llm.is_available else None, on_progress=on_progress)

    on_progress("markdown")
    md = render_all_markdown(report_data, narratives, output_dir / "markdown", profile_path)
    on_progress("html")
    html = render_all_html(report_data, narratives, output_dir / "html", profile_path)

    docx: dict[str, Path] = {}
    if load_report_spec(profile_path).docx_outputs:
        from terminator.render.docx_report import render_all_docx

        on_progress("docx")
        docx = render_all_docx(report_data, narratives, output_dir / "docx", profile_path)

    on_progress("xlsx")
    ledger = render_all_ledger(report_data, output_dir / "ledger", profile_path)
    return {**md, **html, **docx, **ledger}


def _run_report_job(job_id: str, profile_path: str, start: str | None, end: str | None) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
    if job is None:
        return

    def log(msg: str) -> None:
        with _jobs_lock:
            job["logs"].append(msg)

    from terminator.progress import percent_for, stage_label

    def progress(stage: str, done: int = 0, total: int = 0, message: str = "") -> None:
        label = stage_label(stage)
        with _jobs_lock:
            if job.get("stage") != stage:
                job["logs"].append(label)
            job.update(stage=stage, stageLabel=label, done=done, total=total, message=message,
                       updatedAt=time.time(), progress=percent_for(stage, done, total))
        logger.info("report job=%s stage=%s %s/%s %s", job_id, stage, done, total, message)

    try:
        started = time.monotonic()
        with _jobs_lock:
            job.update(status="running", startedAt=time.time())
        try:
            timing_scope = _report_timing_scope(Path(profile_path), start, end, job.get("configStamp"))
        except (OSError, ValueError, RuntimeError):
            timing_scope = None
        progress("profile")
        log("加载 profile")

        try:
            from terminator.api.metric_check import check_profile as _precheck

            report = _precheck(profile_path)
            for finding in report.get("findings") or []:
                mark = "阻断" if finding.get("severity") == "blocking" else "注意"
                log(f"预检[{mark}] {finding.get('message')}")
                if finding.get("fix"):
                    log(f"  改法：{finding['fix']}")
            if not report.get("findings"):
                log("预检通过：指标、上游依赖、字段引用都没发现问题")
        except Exception as exc:
            log(f"预检没跑成（不影响本次运行）：{exc}")

        from terminator.agent_core import TerminatorAgent
        from terminator.output_naming import build_output_path

        out = build_output_path(str(REPO_ROOT / "outputs"))


        cfg = {}
        try:
            cfg = load_profile(profile_path)
        except Exception:
            pass

        story = bool(cfg and mock_data.story_matches(cfg, Path(profile_path).name))
        use_mock = story or bool(cfg and not requires_real(cfg) and not modules.es_reachable(cfg))
        pinned = None
        pinned_aux = None
        if cfg and local(cfg["data"]):
            from terminator.data.link_sources import auxiliary_current

            pinned_aux = auxiliary_current(Path(profile_path), cfg["data"])
            confirmed_aux = job.get("configStamp", {}).get("auxiliary")
            if (confirmed_aux[3] if confirmed_aux else None) != (pinned_aux.path.name if pinned_aux else None):
                raise ValueError("辅助字典版本与确认时不一致，请重新生成")
            if pinned_aux:
                log(f"辅助字典 · {pinned_aux.dataset} · v{pinned_aux.version} · {pinned_aux.rows} 行")
            pinned = dataset.current(Path(profile_path), cfg["data"])
            stamp = job.get("configStamp", {}).get("dataset")
            if stamp and stamp[3] != pinned.path.name:
                raise ValueError("本地数据版本与确认时不一致，请重新生成")
            log(f"本地 DuckDB · {pinned.dataset} · v{pinned.version} · {pinned.rows} 行")
        if use_mock:
            log("使用方案内置的虚构示例数据" if story else "ES 不可达 → 走 mock 数据（产物结构与真实跑一致，内容为虚构）")
            progress("metrics", message="加载示例数据")
            report_data = _build_mock_report_data(profile_path)
            log(f"渲染 → 输出目录 {out.name}")
            produced = _render_with_report_data(report_data, out, profile_path, progress)
        else:
            agent = TerminatorAgent()
            if pinned:
                agent.snapshot = pinned
                agent.aux_snapshot = pinned_aux
                agent.aux_pinned = True
            log(f"分析指标 → 输出目录 {out.name}")
            produced = agent.generate_report(out, start, end, profile_path, on_progress=progress)
        progress("manifest")
        outputs = []
        seen: set[str] = set()
        for key, path in sorted((produced or {}).items()):
            p = Path(path)
            if not p.is_file():
                continue
            name = p.name
            if name in seen:
                name = f"{key}-{name}"
            seen.add(name)
            try:
                rel = str(p.relative_to(out))
            except ValueError:
                rel = name
            outputs.append(
                {
                    "name": name,
                    "path": str(p),
                    "size": p.stat().st_size,
                    "rel": rel,
                }
            )
        produced_at = time.time()
        elapsed = time.monotonic() - started
        timing = None
        if outputs and not use_mock and timing_scope:
            from terminator.report_timing import timing_sample

            try:
                if timing_scope == _report_timing_scope(Path(profile_path), start, end):
                    timing = timing_sample(timing_scope, produced_at, elapsed)
            except (OSError, ValueError, RuntimeError):
                pass
        try:
            from terminator.report_history import archive_month, write_manifest

            report_month = archive_month((cfg.get("data") or {}).get("target_month")) if not (use_mock or start or end) else ""
            write_manifest(
                Path(out),
                profile=Path(profile_path).name,
                title=_report_display_title(cfg, Path(profile_path).name),
                generated_at=produced_at,
                outputs=produced or {},
                extra={"job_id": job_id, "engine": engine_of(cfg.get("data", {})), "mock": use_mock,
                       **({"timing": timing} if timing else {}),
                       **({"report_month": report_month} if report_month else {}),
                       **({"dataset": pinned.info()} if pinned else {})},
            )
        except Exception as exc:
            log(f"manifest 写入失败（不影响产物）: {exc}")

        with _jobs_lock:
            job["outputs"] = outputs
            job["mock"] = use_mock
            if timing:
                job["timing"] = timing
            job.update(progress=100, stage="done", stageLabel=stage_label("done"), message="", updatedAt=time.time())
            job["finishedAt"] = time.time()
            job["status"] = "done"
        log(f"完成，产物 {len(outputs)} 个")
    except Exception as exc:
        with _jobs_lock:
            job["status"] = "error"
            job["finishedAt"] = time.time()
            job["error"] = str(exc)
        log(f"失败: {exc}")


app = create_app()
