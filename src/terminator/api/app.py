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
import shutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO, Literal

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from terminator.api.table_details import DetailRequest, TableDetails
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
import yaml

from terminator import __version__, chat_saved_layout, report_resume
from terminator.analysis.metrics._registry import UNIVERSAL_PARAMS, metric_module
from terminator.api.editor_recovery import recovery_router
from terminator.api.archive_selection import archive_selection_router
from terminator.api.formal_profile_changes import (
    field_change as plan_field_change, profile_display_name as _profile_display_name,
    title_change as plan_title_change, validate_profile_files,
)
from terminator.progress import PreviewCancelled
from terminator.api import mock_data, model_service, modules, operations, preview_cache, preview_progress, profiles_io, report_jobs, settings_routes, trial_context
from terminator.api import response_types as responses
from terminator.api.request_log import RequestLogMiddleware
from terminator.api.chat_routes import chat_router
from terminator.analysis.portable import AnalysisSpec
from terminator.analysis.portable.query import bind, primary_query
from terminator.analysis.portable.runtime import local_support
from terminator.api.analysis_setup import AnalysisSetup, source_info, starter, validate_binding
from terminator.api.backup import BackupDownload, export_index
from terminator.data import dataset
from terminator.data.source import engine_of, has_analysis, local, requires_real
from terminator.api.field_impact import describe_impact
from terminator.api.file_check import SUPPORTED_FORMATS
from terminator.api.fields_io import FieldsConflict, write_fields
from terminator.api.group_field import GroupConflict, change_group_field, group_fields, query_fields, semantic_fields
from terminator.api.import_archive import UPLOAD_MIB, Archive, read_archive
from terminator.api.resumable_import import TABLE_MIB, ImportUploads, upload_router
from terminator.analysis.result_store import ResultKey, ResultStore
from terminator.data.import_history import ImportHistory
from terminator.report_findings import FindingReview, recorded_review
from terminator.data.revisions import revision as source_revision
from terminator.api.workbook_preview import WorkbookPreview, preview_workbook
from terminator.config import settings as runtime_settings
from terminator.config.profile import (
    ProfileError,
    _find_config_file,
    _load_config_file,
    clear_profile_caches,
    load_metric_requirements,
    load_profile,
    load_report_spec,
    metric_requirements_from_profile,
    read_profile,
    read_profile_listing,
    report_spec_from_profile,
)
from terminator.data.field_pool import PoolFieldType, selected_fields
from terminator.data.field_pool import check_field_names as _check_field_names
from terminator.logger import get_logger, setup_logger

REPO_ROOT = Path(__file__).resolve().parents[3]
PROFILES_DIR = REPO_ROOT / "profiles"
LOG_DIR = REPO_ROOT / "logs"


def _check_import_file(file: UploadFile) -> tuple[str, str]:
    shown = (file.filename or "").strip()
    lowered = shown.lower()
    if not lowered.endswith(SUPPORTED_FORMATS):
        raise HTTPException(400, "请选择 Excel、UTF-8 CSV 或 ZIP 文件")
    size = file.file.seek(0, os.SEEK_END)
    file.file.seek(0)
    if not size:
        raise HTTPException(400, "文件是空的")
    limit = UPLOAD_MIB if lowered.endswith(".zip") else TABLE_MIB
    if size > limit * 1024 * 1024:
        raise HTTPException(400, f"文件超过 {limit} MiB，请先在本地拆分")
    return shown, lowered


def _bounded_import_source_rows(source: BinaryIO, suffix: str, sheet_name: str | int) -> int | None:
    """Optional uploaded-file count, not validation against mapping or the destination."""
    from zipfile import BadZipFile, ZipFile

    from terminator.data.excel_loader import _engine, read_sheet

    if suffix not in {".csv", ".xlsx", ".xlsm"}:
        return None
    max_rows = 20_000
    try:
        if source.seek(0, io.SEEK_END) > 2 * 1024**2:
            return None
        source.seek(0)
        if suffix != ".csv":
            with ZipFile(source) as book:
                if sum(item.file_size for item in book.infolist()) > 8 * 1024**2:
                    return None
            source.seek(0)
        rows = len(read_sheet(source, suffix=suffix, sheet_name=sheet_name, engine=_engine(),
                              nrows=max_rows + 1, usecols=[0]))
        return rows if rows <= max_rows else None
    except (BadZipFile, OSError, ValueError):
        return None
    finally:
        source.seek(0)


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
    if metrics_path := _find_config_file(root, "metrics"):
        if b"evidence_source" in metrics_path.read_bytes():
            from terminator.config.profile import _load_config_file
            from terminator.data import auxiliary_evidence

            data_path = _find_config_file(root, "data")
            if data_path:
                items = _load_config_file(metrics_path).get("metrics") or []
                evidence = auxiliary_evidence.freeze(root, _load_config_file(data_path), items)
                if evidence:
                    snapshot["auxiliary_evidence"] = ("auxiliary_evidence", 0, len(evidence),
                                                       auxiliary_evidence.stamp(evidence))
    from terminator.business_rules import rule_revision

    if rules:=rule_revision(root):
        snapshot["business_rules"]=("business_rules",0,0,rules)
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


def _preview_revision(target: Path, data: dict[str, Any], snapshot: dict | None = None) -> str:
    if snapshot is None:
        snapshot = _profile_config_snapshot(str(target))
    settings = runtime_settings.get_settings()
    runtime = settings.model_dump(mode="json")
    source = None if local(data) else preview_cache.es_revision(data.get("es_index") or settings.es_index)
    revision = operations.digest([target.name, snapshot, runtime])
    return revision if source is None else operations.digest([revision, source])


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
        if "business_rules" in changed:
            return True, "业务规则已更新，请重新生成报告"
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
    summaryInputsOnly: StrictBool = False
    trialFor: str | None = Field(None, min_length=1, max_length=120)
    scopeRevision: str | None = Field(None, description="确认时回传首次响应的 scope.revision，防止执行范围变化")


class ReportMonthRequest(BaseModel):
    month: str
    expectedRevision: str


class ReportMonthResponse(BaseModel):
    ok: bool
    month: str
    revision: str


class ReportRunRequest(BaseModel):
    profile: str = "mock_library"
    startDate: str | None = None
    endDate: str | None = None


class ReportResumeRequest(BaseModel):
    mode: Literal["continue", "discard", "restart"]


class PoolField(BaseModel):
    name: str
    type: PoolFieldType
    role: Literal["display", "calculate"] = "display"
    alias: str | None = None


from terminator.api.profile_sources import BlankStructure, BlankStructureCopy


class ProfileCreateRequest(BaseModel):
    """以字段池、完整设计方案或已有方案为来源创建方案。复制时不接受新的设计。"""

    model_config = {"extra": "forbid"}

    name: str = Field(..., description="新 profile 名")
    from_: str | None = Field(None, alias="from", description="复制来源 profile 名")
    title: str | None = Field(None, description="报告标题，留空用名字")
    fields: list[PoolField] | None = Field(None, min_length=1)
    engine: Literal["duckdb", "elasticsearch"] | None = None
    analysis: AnalysisSetup | None = None
    existing_index: str | None = Field(default=None, min_length=1, max_length=255)
    blank_structure_copy: BlankStructureCopy | None = None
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
    expected_metric: str | None = Field(None, max_length=240_000)
    remove_params: list[str] = Field(default_factory=list, max_length=100)


def _append_metric(
    target: Path, req: MetricCreateRequest,
) -> tuple[list[str], tuple[str, int, int, str], tuple[str, int, int, str]]:
    if modules.module_schema(req.module) is None:
        raise ValueError(f"未知模块：{req.module}")
    allowed = set(getattr(metric_module(req.module), "PARAM_KEYS", ())) | set(UNIVERSAL_PARAMS)
    if req.module == "history_compare" and "source_path" in req.params:
        raise ValueError("请选择历史清单文件，表单不接收服务端路径")
    if req.module == "aggregate":
        if req.params or req.analysis is None:
            raise ValueError("通用聚合请用 analysis 提交统计定义，不能混用旧参数")
    elif req.analysis is not None:
        raise ValueError("只有通用聚合模块接受 analysis 定义")
    summary_rebind = (req.module == "chapter_summary" and req.expected_metric is not None
                      and "inputs" in req.model_fields_set)
    adjacent_candidate = req.module == "period_decomposition" and (
        req.params.get("adjacent_periods") is True or req.expected_metric is not None)
    if req.inputs and not (summary_rebind or adjacent_candidate) and req.module not in {"result_projection", "rank_movement", "metric_formula", "result_key_join", "auxiliary_evidence", "within_group_rank", "row_formula", "category_concentration"}:
        raise ValueError("此表单不支持绑定上游")
    unknown = req.params.keys() - allowed
    if unknown:
        raise ValueError(f"含未声明参数：{', '.join(sorted(unknown))}")
    if req.remove_params and req.expected_metric is None:
        raise ValueError("只有编辑已有指标可以清除参数")
    if req.expected_metric is not None and (req.expected_cleaning is not None or req.module == "source_cleaning"):
        raise ValueError("本地清洗规则请使用原有编辑入口")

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
        if existing is not None and req.expected_cleaning is None and req.expected_metric is None:
            raise HTTPException(409, f"指标 id 已存在：{req.id}")
        if req.expected_metric is not None:
            from terminator.api.metric_edit import MetricEditConflict, verify_expected_metric

            try:
                verify_expected_metric(req.expected_metric, existing, req.id, req.module)
            except MetricEditConflict as exc:
                raise HTTPException(409, str(exc)) from exc
        inputs = req.inputs if "inputs" in req.model_fields_set else (existing or {}).get("inputs") or {}
        if "field" in allowed and not str(req.params.get("field", (existing or {}).get("field")) or "").strip():
            raise ValueError("field 必填：请从字段池选择聚合字段")
        connected = cfg["data"].get("connected_read_only") is True
        needs_fields = (req.module in {"terms_nested", "date_histogram_nested"}
                        or any(key.endswith("field") for key in req.params))
        pool = {entry["name"] for entry in query_fields(cfg["data"], target)} if needs_fields else set()
        if req.module in {"classification_review", "column_quality"} and not connected:
            pool = {entry["name"] for entry in semantic_fields(cfg["data"])}
        params = dict(req.params)
        if req.module == "history_compare" and "history_items" in params:
            from terminator.analysis.metrics.standalone.history_list import parse_source

            params["history_items"] = parse_source(params["history_items"])
        if req.module == "result_projection" and "projection_columns" in params:
            from terminator.analysis.metrics.standalone.result_projection import parse_projection_submission

            params["projection_columns"] = parse_projection_submission(params["projection_columns"])
        if req.module == "terms_nested":
            from terminator.api.nested_metric_edit import LEVELS, nested_params

            locked = {"base_filter", "sub_agg_name", "sub2_agg_name"}
            if (locked & (params.keys() | set(req.remove_params))) or (set(LEVELS) & set(req.remove_params)):
                raise ValueError("表单不能删除旧子聚合或更改旧筛选和结果名称")
            params = nested_params(params, existing, cfg["data"], allowed_fields=pool)
            if existing is None and "sub_agg" not in params:
                raise ValueError("请配置至少一层子统计")
        if req.module == "chapter_summary":
            from terminator.api.metric_edit import chapter_summary_params

            params = chapter_summary_params(params, inputs)
        if req.module == "topic_coverage" and any(
            key in params and (type(params[key]) is not int or not 1 <= params[key] <= 100_000)
            for key in ("display_top_n", "emerging_top_n", "emerge_min")
        ):
            raise ValueError("主题覆盖阈值须为 1–100000 的整数")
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
            if (pool or connected) and key.endswith("field"):
                if any(v not in pool for v in (value if isinstance(value, list) else [value])):
                    raise ValueError(f"{key} 必须来自当前字段池")
        if local(cfg["data"]):
            local_support(req.module, inputs, metric_module(req.module))
        if req.analysis is not None:
            try:
                bind(req.analysis, {"data_profile": cfg["data"]})
            except ValueError as exc:
                raise ValueError(f"指标 {req.id}：{exc}") from exc
            params = req.analysis.model_dump(exclude_none=True)
        if req.expected_metric is not None:
            from terminator.api.metric_edit import merge_metric_params

            if req.analysis is not None:
                base = {key: value for key, value in existing.items() if key not in AnalysisSpec.model_fields}
                definition = {**base, **params}
            else:
                definition = merge_metric_params(existing, params, req.remove_params, allowed)
            if "inputs" in req.model_fields_set:
                definition["inputs"] = inputs
            if summary_rebind:
                from terminator.api.metric_edit import validate_summary_inputs, validate_summary_picks

                validate_summary_inputs(inputs)
                validate_summary_picks(definition.get("pick", {}), inputs)
                old_inputs = existing.get("inputs") or {}
                added = {alias for alias, mid in inputs.items() if old_inputs.get(alias) != mid}
                if any(not definition.get("pick", {}).get(alias) for alias in added):
                    raise ValueError("请选择每个新绑定来源的结果字段，不能默认发送所有数据")
                new_sources = {inputs[alias] for alias in added}
                if any(item["module"] == "aggregate" and item["id"] in new_sources for item in metrics):
                    raise ValueError("章节摘要不能直接引用通用聚合，请先组合为明确的结果行集")
        else:
            definition = {"id": req.id, "module": req.module, **params}
        if "field" in allowed and not str(definition.get("field") or "").strip():
            raise ValueError("field 必填：请从字段池选择聚合字段")
        adjacent_binding = req.module == "period_decomposition" and definition.get("adjacent_periods") is True
        if adjacent_candidate and req.inputs and not adjacent_binding:
            raise ValueError("旧两期表单不支持改绑上游")
        if (adjacent_binding or req.module in {"result_projection", "rank_movement", "metric_formula", "result_key_join"}
                or req.module == "within_group_rank" and (inputs or any(k.startswith("rank_result_") for k in definition))
                or req.module == "row_formula" and (inputs or any(k.startswith("formula_result_") for k in definition))
                or req.module == "category_concentration" and (inputs or any(k.startswith("concentration_") for k in definition))):
            from terminator.analysis.metrics.result_contract import validate_links

            definition["inputs"] = inputs
            validate_links([definition], {m["id"]: m for m in metrics})
            plan = modules.preview_plan(target.name, definition, profiles_dir=target.parent, profile_config=cfg)
            plan.require_complete()
            if plan.llm_ids:
                raise ValueError("此组合入口仅支持可直接核对的非模型结果")
        if req.module == "auxiliary_evidence":
            from terminator.analysis.metrics.standalone.auxiliary_evidence import binding
            from terminator.data import auxiliary_evidence

            definition["inputs"] = inputs
            binding(definition, {m["id"]: m for m in metrics})
            ref = auxiliary_evidence.binding(definition)
            auxiliary_evidence.load(target, cfg["data"], ref[0], ref[1], mode=ref[2])
            plan = modules.preview_plan(target.name, definition, profiles_dir=target.parent, profile_config=cfg)
            plan.require_complete()
            if plan.llm_ids - {req.id}:
                raise ValueError("辅助资料只接受确定性上游，不借模型建议补事实")
        if req.module == "history_compare" and definition.get("history_evidence_source"):
            from terminator.analysis.metrics.standalone.history_list import EXACT_LABEL, validate_fields
            from terminator.data import auxiliary_evidence

            if (definition.get("history_match_mode") != EXACT_LABEL or definition.get("history_items") is not None
                    or definition.get("source_path") or definition.get("scope", "default") != "default"):
                raise ValueError("版本化历史资料只用于当前方案的精确标签核对")
            ref = auxiliary_evidence.binding(definition)
            snap = auxiliary_evidence.load(target, cfg["data"], ref[0], ref[1], mode="history")
            validate_fields(definition, snap.rows)
        if req.expected_metric is not None:
            from terminator.api.metric_edit import validate_metric_edit

            validate_metric_edit(metrics, definition)
            modules.preview_plan(target.name, definition, profiles_dir=target.parent, profile_config=cfg).require_complete()
        if req.module == "history_compare" and "history_items" in definition:
            from terminator.analysis.metrics.standalone.history_list import parse_source, validate_fields

            source = parse_source(definition["history_items"])
            validate_fields(definition, None if source is None else source["rows"])
        if req.module == "column_quality":
            from terminator.analysis.metrics.standalone.quality_columns import parse_rules, score_topics

            if score_topics.enabled(definition):
                from terminator.analysis.portable.definition import NUMERIC, TEXT

                setup = score_topics.configuration(definition, parse_rules(definition.get("quality_rules")))
                types = cfg["data"].get("field_types") or {}
                if types.get(setup.score) not in NUMERIC | TEXT or types.get(setup.topic) not in TEXT:
                    raise ValueError("请选择文本主题和文本或数值评分列")
        if req.module == "classification_review":
            from terminator.analysis.metrics.standalone.classification_review import configuration

            policy = configuration(definition)
            from terminator.data.link_sources import type_family

            types = cfg["data"].get("field_types") or {}
            main = [*policy.left, policy.main_month, policy.observed]
            if policy.rule_filter:
                main.append(policy.rule_filter.field)
            if any(name not in types or type_family(types[name]) != "text" for name in main):
                raise ValueError("分类核对请从当前字段池选用文本规则键、账期和分类")
            if definition.get("scope", "default") != "default":
                raise ValueError("分类核对只使用方案当前的授权账期")
        if req.module == "elapsed_duration_audit":
            from terminator.analysis.metrics.standalone.elapsed_duration_audit import Rules

            Rules.parse(definition, cfg["data"])
        if req.module == "topic_facts":
            from terminator.analysis.metrics.standalone.topic_text_review import Rules

            Rules.parse(definition, cfg["data"])
        if req.module == "duplicate_groups":
            from terminator.analysis.metrics.standalone.duplicate_exact import ExactPolicy, diagnostic_fields
            from terminator.analysis.metrics.standalone.duplicate_intake import Rules as IntakeRules

            from terminator.analysis.metrics.standalone.similar_review import Rules

            diagnostic_fields(definition, cfg["data"])
            IntakeRules.parse(definition, cfg["data"])
            policy = ExactPolicy.parse(definition)
            Rules.parse(definition, policy, cfg["data"])
            threshold = params.get("similarity_threshold", 0.9)
            if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
                raise ValueError("相似度阈值应在 0 至 1 之间")
        if req.module == "case_calculation" or (req.module == "row_formula" and not inputs):
            from terminator.analysis.metrics.standalone.formulas import prepare

            prepare(req.module,definition,{"data_profile":cfg["data"]})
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
        "adapter": "field_pool" if fields or engine == "duckdb" else "excel", "required_fields": names,
    }
    if req.existing_index:
        if engine != "elasticsearch" or not fields or plan:
            raise ValueError("连接现有索引需要从已核对字段建立方案")
        data.update(es_index=req.existing_index, engine=engine, connected_read_only=True)
    elif engine == "duckdb":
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
    blank_local = req.engine == "duckdb" and not ({"fields", "analysis", "group_field"} & req.model_fields_set) and not plan
    if not blank_local and (req.engine == "duckdb" or req.analysis is not None or req.existing_index):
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
    findingsData: BlockDataModel | None = None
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
    overviewPreview: dict[str, Any] | None = None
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
    previewFetchedAt: str | None = None
    title: str = ""
    outputs: dict[str, Any] = Field(default_factory=dict)
    theme: ThemeSpec | None = None
    numberDisplay: dict[str, Any] | None = None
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


class ModuleEngineSupport(BaseModel):
    state: Literal["direct", "conditional", "needs_binding", "unavailable"]
    reason: str
    alternative: str | None = None


class ModuleEngineMatrix(BaseModel):
    duckdb: ModuleEngineSupport
    elasticsearch: ModuleEngineSupport


class ModuleSchemaModel(BaseModel):
    """`/api/modules` 里的一条。

    `output_fields` 是模块产出的字段名，前端拿它判断「这个指标能出什么」——
    空的模块确实存在（`date_range` 就没有），所以不能设 required。
    """

    name: str
    params: list[ModuleParam]
    output_fields: list[str]
    execution: Literal["portable", "derived", "elasticsearch"] = "elasticsearch"
    engine_support: ModuleEngineMatrix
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
    findingReview: FindingReview | None = None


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
    findingGaps: int | None = None


class ReportHistoryResponse(BaseModel):
    entries: list[HistoryEntryModel]


class HistoryFileModel(BaseModel):
    """历史产物里的一个文件。`rel` 是相对产物目录的路径，前端拿它拼 URL。"""

    rel: str
    name: str
    format: str
    size: int


class HistoryRuleUse(BaseModel):
    version: int
    kind: Literal["ranking", "sample", "terminology"]
    period: str
    location: str
    metric: str
    output: Literal["markdown", "html", "docx", "ledger", "narrative"]


class HistoryFilesResponse(BaseModel):
    name: str
    files: list[HistoryFileModel]
    businessRuleUsage: list[HistoryRuleUse] | None = None
    esOrderEvidence: bool = False
    findingReview: FindingReview | None = None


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


def _report_display_title(cfg: dict[str, Any], name: str) -> str:
    if (cfg.get("report") or {}).get("title"):
        return _profile_display_name(cfg, name)
    templates = (cfg.get("render") or {}).get("content_templates") or {}
    return str(templates.get("report_title") or "")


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
    from terminator.analysis.preview_worker import preview_lifespan
    from terminator.api.report_es_archive_routes import archive_order_lifespan, es_evidence_routes

    app = FastAPI(
        lifespan=archive_order_lifespan(REPO_ROOT / "data", preview_lifespan),
        title="Terminator Report API",
        description="Profile 驱动的报告生成引擎的 HTTP 薄壳",
        version=__version__,
    )
    from terminator.api.report_reading import review_router

    app.include_router(model_service.router)
    from terminator.api.profile_sources import router as profile_sources_router

    app.include_router(profile_sources_router)

    from terminator.api.es_month_append import es_month_append_router

    app.include_router(es_month_append_router(PROFILES_DIR))
    from terminator.api.profile_migration import profile_migration_router

    app.include_router(profile_migration_router(PROFILES_DIR, _operation_version))
    from terminator.api.metric_scope_routes import metric_scope_router

    def scope_write_ready(name: str) -> bool:
        with _jobs_lock:
            return not any(job["profile"] == name and job["status"] in report_jobs.ACTIVE for job in _jobs.values())

    app.include_router(metric_scope_router(PROFILES_DIR, _operation_version, scope_write_ready))
    from terminator.api.profile_import import profile_import_router

    app.include_router(profile_import_router(PROFILES_DIR))
    from terminator.api.word_style import router as word_style_router

    app.include_router(word_style_router)
    from terminator.api.word_compare import router as word_compare_router
    app.include_router(word_compare_router)

    from terminator.api.evidence_paragraph_review import router as paragraph_review_router

    app.include_router(paragraph_review_router(lambda: PROFILES_DIR, _operation_version,
                                                lambda: clear_profile_caches(keep_preview_results=True)))
    from terminator.api.history_list import router as history_list_router

    app.include_router(history_list_router)

    from terminator.api.auxiliary_evidence_routes import router as auxiliary_evidence_router

    app.include_router(auxiliary_evidence_router(PROFILES_DIR, preview_cache.clear))
    app.include_router(archive_selection_router(PROFILES_DIR, REPO_ROOT / "outputs"))
    from terminator.api.report_terminology_routes import router as report_terminology_router

    app.include_router(report_terminology_router(PROFILES_DIR, REPO_ROOT / "outputs"))
    app.include_router(es_evidence_routes(PROFILES_DIR, REPO_ROOT / "outputs", REPO_ROOT / "data"))
    app.include_router(recovery_router(PROFILES_DIR, REPO_ROOT / "data" / "editor-recovery.sqlite3", _operation_version))
    from terminator.api.batch_delivery import batch_router
    from terminator.api.report_delivery_routes import ArchiveBatchAuthorization
    archive_batch=ArchiveBatchAuthorization()
    from terminator.api.business_rule_routes import business_rule_routes

    app.include_router(business_rule_routes(PROFILES_DIR, REPO_ROOT / "data"))
    app.include_router(review_router(
        REPO_ROOT / "data" / "report_reviews", PROFILES_DIR,
        lambda plan, name: _new_profile_parts(ProfileCreateRequest.model_validate(plan), name),
        outputs_root=REPO_ROOT / "outputs", batch_gate=archive_batch,
    ))
    app.include_router(batch_router(PROFILES_DIR, REPO_ROOT / "batch-delivery", archive_check=archive_batch))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-DAT-Turn-ID", "X-DAT-Revision-Before", "X-DAT-Revision-After"],
    )

    uploads = ImportUploads(REPO_ROOT / "data" / "import-uploads")
    receipts = operations.Operations(REPO_ROOT / "data" / "operation-receipts.sqlite3", uploads=uploads)
    from terminator.api.ledger_header_review import HeaderReviews

    header_reviews = HeaderReviews()

    def header_basis(target: Path, cfg: dict, revision: str):
        from terminator.api.profile_sources import verify_saved_source

        if _operation_version(target) != revision:
            raise HTTPException(409, "正式方案有变化，请重新打开台账后再核对")
        verify_saved_source(cfg["data"])
        store = ResultStore(target, cfg, metric_requirements_from_profile(cfg), runtime_settings.get_settings())
        key = store.key()
        basis = operations.digest([revision, key.legacy]) if key else None
        return basis, store, key

    def verify_header_reviews(target: Path, revision: str, ledgers: dict, proofs: list) -> None:
        if not proofs:
            return
        from terminator.api.ledger_header_review import validate_replacements

        cfg = read_profile(str(target))
        basis, _, _ = header_basis(target, cfg, revision)
        claimed: set[str] = set()
        for proof in proofs:
            keys = set(proof.keys)
            if len(keys) != len(proof.keys) or claimed.intersection(keys) or not keys <= ledgers.keys():
                raise HTTPException(409, "待保存台账与批建预检的确认范围不同，请重新核对")
            candidates = {key: ledgers[key] for key in ledgers if key in keys}
            validate_replacements(cfg.get("render") or {}, candidates, proposed=ledgers)
            header_reviews.check(target, basis, candidates, proof.token)
            claimed.update(keys)
    mutation_lock = asyncio.Lock()

    @app.middleware("http")
    async def lock_operation(request: Request, call_next):
        path = request.url.path
        write = request.method == "PUT" or (request.method == "POST" and (
            path == "/api/reports/run" or path.startswith("/api/operations/") or
            re.fullmatch(r"/api/profiles/[^/]+/(import|field-aliases|metrics|es-month-append/commit)", path)
        ))
        if not write:
            return await call_next(request)
        async with mutation_lock:
            if path.startswith("/api/profiles/") or path == "/api/settings":
                with _jobs_lock:
                    guarded = [j["profile"] for j in _jobs.values() if j.get("operationId")
                               and j["status"] in report_jobs.ACTIVE]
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
        fixtures = {
            "mock_library", "mock_cafe", "mock_gameops", "mock_compat193", "mock_e2e_324",
            "mock_e2e_340", "mock_e2e_342", "mock_e2e_funnel", "mock_e2e_newmods",
        }
        for entry in sorted(PROFILES_DIR.iterdir()):
            if entry.name in fixtures:
                continue
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            try:
                cfg = read_profile_listing(str(entry))
            except Exception:
                continue
            items.append({"name": entry.name, "description": _profile_display_name(cfg, entry.name)})
        return {"profiles": items}


    from terminator.api.profile_plan import PROFILE_NAME_RE as _PROFILE_NAME_RE

    @app.get("/api/profile-sources/{name}/blank-structure", response_model=BlankStructure)
    def check_blank_structure(name: str) -> BlankStructure:
        from terminator.api.profile_sources import blank_structure

        return blank_structure(PROFILES_DIR, name, _operation_version)[0]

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
        blueprint = req.blank_structure_copy
        if blueprint is not None and (
            source or req.engine != "elasticsearch" or not req.existing_index
            or {"analysis", "group_field", "metrics", "chapters", "sections"} & req.model_fields_set
        ):
            raise HTTPException(400, "复制空白结构仅可连接经核对的现有索引，不能同时提交其他设计")
        src = None
        if source:
            if Path(source).name != source or source in {".", ".."}:
                raise HTTPException(400, "来源必须是 Profile 名称")
            src = root / source
            if src.resolve() != src or src.is_symlink():
                raise HTTPException(400, "来源 Profile 不能使用目录链接")
            if not src.is_dir():
                raise HTTPException(404, f"来源 profile 不存在: {source}")
            from terminator.api.profile_sources import verify_saved_source

            verify_saved_source(read_profile(str(src))["data"])

        if source and {"metrics", "chapters", "sections", "fields", "engine", "analysis", "existing_index"} & req.model_fields_set:
            raise HTTPException(400, "复制方案时不能同时提交新设计")
        if source and req.group_field is not None:
            raise HTTPException(400, "复制 Profile 时不能指定分组字段")
        if req.existing_index is not None:
            from terminator.api.profile_sources import inspect_existing_index

            verified = inspect_existing_index(req.existing_index)
            available = {field.name: field.type for field in verified.fields}
            if not req.fields or any(available.get(field.name) != field.type for field in req.fields):
                raise HTTPException(409, "索引字段或类型发生变化，请重新核对")
        try:
            parts = _new_profile_parts(req, name) if src is None else {}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        if blueprint is not None:
            from terminator.api.profile_sources import blank_structure

            checked, original = blank_structure(root, blueprint.source, _operation_version)
            if checked.revision != blueprint.revision:
                raise HTTPException(409, "空白草稿已经变更，请重新从来源核对")
            declared = original["data"].get("field_types") or {}
            if any(available.get(field) != kind or parts["data"]["field_types"].get(field) != kind
                   for field, kind in declared.items()):
                raise HTTPException(409, "草稿已声明的字段需在索引中选用且类型一致；未创建方案")
            chosen_title = str(req.title or checked.title)
            report = original["report"]
            render = original.get("render") or {}
            parts["report"].update(report, title=chosen_title, outputs=report.get("outputs") or parts["report"]["outputs"])
            parts["render"] = {**render, "content_templates": {
                **(render.get("content_templates") or {}), "report_title": chosen_title,
            }}
            parts["metrics"] = original["metrics"]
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

        if blueprint is not None:
            try:
                if blank_structure(root, blueprint.source, _operation_version)[0].revision != blueprint.revision:
                    raise HTTPException(409, "空白草稿在创建时发生变化，请重新核对")
                refreshed = inspect_existing_index(req.existing_index)
                mapping = {field.name: field.type for field in refreshed.fields}
                if any(mapping.get(field.name) != field.type for field in req.fields):
                    raise HTTPException(409, "索引字段或类型在创建时发生变化；未创建方案")
            except Exception:
                shutil.rmtree(target, ignore_errors=True)
                clear_profile_caches()
                raise
        return {"ok": True, "name": name, "from": blueprint.source if blueprint else source or None}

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
        """预检 Excel / CSV（100 MiB）或按列名合并的 ZIP（512 MiB），返回映射、缺列及跳过清单。"""
        return inspect_import_headers(name, file)

    def inspect_import_headers(name: str, file: UploadFile, *, digest: str | None = None) -> dict[str, Any]:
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
                # A keyed merge must verify every input record against the actual
                # index, even when the exact same ZIP was imported before.
                history = ImportHistory.open(target, data) if local(data) or not data.get("identity_fields") else None
                archive = read_archive(file.file, data, history=history)
                headers, sample_rows, sheet_names, active_sheet = archive.headers, archive.samples, [], None
            else:
                headers, sample_rows, sheet_names, active_sheet = _read_header_and_rows(file.file, lowered)
            digest = digest if digest is not None else operations.file_digest(file)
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
            elif not archive and data.get("adapter", "field_pool") == "field_pool":
                rows = _bounded_import_source_rows(file.file, Path(lowered).suffix, data.get("sheet_name") or 0)
                if rows is not None:
                    local_info = {"sourceRows": rows}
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
                if archive.history and archive.history.reused:
                    preview["reusableRows"] = archive.history.reused
                    preview["previousMapping"] = archive.history.previous["mapping"]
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
                archive.close()

    def authorize_upload(name: str) -> None:
        target = operations.target_for(PROFILES_DIR, name)
        try:
            data = read_profile(str(target)).get("data") or {}
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc
        if data.get("connected_read_only") is True:
            raise HTTPException(403, "此方案连接既有索引，仅供读取，不可导入或替换。")

    app.include_router(upload_router(uploads, authorize_upload, inspect_import_headers))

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
        *, revision: str | None = None, append_by_content: bool = False, merge_fields=None, preview=False, expected_plan=None, append_checkpoint=None,
    ) -> dict[str, Any]:
        from terminator.agent_core import TerminatorAgent
        from terminator.data.es_import_merge import MergeWriteError, StaleMergePlan
        from terminator.data.importer import AppendWriteError
        from terminator.api.modules import es_reachable
        from terminator.config.settings import get_settings

        with ExitStack() as stack, TemporaryDirectory(prefix="dat_zip_") as tmp:
            stack.callback(archive.close)
            try:
                cfg = read_profile(str(target))
                keys = operations.import_identity(cfg["data"], recreate, append_by_content)
                is_local = local(cfg["data"])
                expected = source_info(target, cfg["data"])["version"] if is_local else None
                if not is_local and not es_reachable(cfg):
                    raise HTTPException(503, "Elasticsearch 连不上，先启动 ES 再导入")
                data = cfg["data"]
                archive = archive.for_import(stack, data, mapping, recreate or merge_fields is not None)
                history = archive.history
                if history and history.reused and source_revision(target, data, get_settings()) != history.version:
                    raise HTTPException(409, "预检后数据已变化，请重新选择 ZIP")
                overrides = (archive.write_parts(Path(tmp), data, mapping, direct=True, exact_selected=bool(keys or merge_fields))
                             if archive.pending_rows else {})
                if history and not recreate and merge_fields is None:
                    overrides["_import_history"] = history
                if append_checkpoint is not None:
                    overrides["_append_checkpoint"] = append_checkpoint
                if revision and _operation_version(target) != revision:
                    raise HTTPException(409, "方案或运行配置已变化，请重新选择 ZIP")
                if preview and not archive.pending_rows:
                    raise ValueError("ZIP 中没有可用于合并的有效记录")
                if not archive.pending_rows:
                    result = {"total": 0, "success": 0, "failed": 0,
                              "index": "" if is_local else data.get("es_index") or get_settings().es_index}
                    if is_local:
                        result["dataset"] = source_info(target, data)
                else:
                    result = TerminatorAgent().import_data(
                        Path(tmp), recreate_index=recreate, profile_path=str(target), overrides=overrides,
                        **({"expected_version": expected} if is_local else {}),
                        **({"merge_fields": merge_fields, "preview": preview, "expected_plan": expected_plan}
                           if merge_fields is not None or preview else {}),
                    )
                    if preview:
                        return result
                    if not is_local and result.get("success"):
                        preview_cache.mark_es_import(result["index"])
                    clear_profile_caches()
                    if history and not recreate and merge_fields is None:
                        history.publish(target, data, mapping, archive, result)
            except (MergeWriteError, AppendWriteError) as exc:
                if exc.receipt["partialWrite"]:
                    preview_cache.mark_es_import(exc.receipt.get("index") or cfg["data"].get("es_index") or get_settings().es_index)
                clear_profile_caches()
                raise HTTPException(409, exc.receipt if revision else str(exc)) from None
            except StaleMergePlan as exc:
                raise HTTPException(409, {"message": str(exc), "notWritten": True}) from None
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
            **{k: result[k] for k in ("added", "updated", "skipped", "targetRows") if k in result},
        }

    @app.post("/api/profiles/{name}/import", response_model=responses.DataImported)
    def import_profile_data(
        name: str,
        file: UploadFile = File(...),
        recreate: bool = False,
        mapping: str | None = Form(None),
        append_by_content: bool = False,
    ) -> dict[str, Any]:
        """按当前方案导入。无标识的 ES 追加需明确启用 append_by_content；本地保留原版本。"""
        return import_upload(name, file, recreate, mapping, append_by_content=append_by_content)

    def import_upload(name: str, file: UploadFile, recreate: bool, mapping: str | None,
                      revision: str | None = None, *, append_by_content: bool = False, merge_fields=None, preview=False, expected_plan=None, append_checkpoint=None) -> dict[str, Any]:
        from terminator.data.es_import_merge import MergeWriteError, StaleMergePlan
        from terminator.data.importer import AppendWriteError
        from terminator.config.settings import get_settings
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        shown, lowered = _check_import_file(file)

        from terminator.api.modules import es_reachable
        from terminator.config.profile import clear_profile_caches, read_profile

        try:
            cfg = read_profile(str(target))
            operations.import_identity(cfg["data"], recreate, append_by_content)
        except (ProfileError, ValueError) as exc:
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
            return import_archive_data(target, shown, archive, recreate, resolved, revision=revision,
                                       append_by_content=append_by_content, merge_fields=merge_fields, preview=preview,
                                       expected_plan=expected_plan, append_checkpoint=append_checkpoint)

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

        if append_checkpoint is not None:
            overrides["_append_checkpoint"] = append_checkpoint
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
                    **({"merge_fields": merge_fields, "preview": preview, "expected_plan": expected_plan}
                       if merge_fields is not None or preview else {}),
                )
                if preview:
                    return result
            if not is_local and result.get("success"):
                preview_cache.mark_es_import(result["index"])
            clear_profile_caches()
        except (MergeWriteError, AppendWriteError) as exc:
            if exc.receipt["partialWrite"]:
                preview_cache.mark_es_import(exc.receipt.get("index") or cfg["data"].get("es_index") or get_settings().es_index)
            clear_profile_caches()
            raise HTTPException(409, exc.receipt if revision else str(exc)) from None
        except StaleMergePlan as exc:
            raise HTTPException(409, {"message": str(exc), "notWritten": True}) from None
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
            **{k: result[k] for k in ("added", "updated", "skipped", "targetRows") if k in result},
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

    @app.get("/api/profiles/{name}/ledgers/transfers", response_model=responses.LedgerTransferOptions)
    def ledger_transfers(name: str) -> dict[str, Any]:
        from terminator.api.ledger_transfer import ledger_transfer_options

        target = operations.target_for(PROFILES_DIR, name)
        validate_profile_files(target)
        revision = _operation_version(target)
        candidates = ledger_transfer_options(read_profile(str(target)))
        if revision != _operation_version(target):
            raise HTTPException(409, "方案已变化，请重新打开台账核对")
        return {"revision": revision, "candidates": candidates}

    @app.put("/api/profiles/{name}/ledgers", response_model=responses.LedgersSaved)
    def put_ledgers(name: str, body: dict[str, Any]) -> dict[str, Any]:
        """只更新 render.ledgers。提交完整配置时传 replace=true。省略时按台账键和工作表位置保留未提交的旧字段。"""
        return write_ledgers(name, body)

    def write_ledgers(name: str, body: dict[str, Any], *, revision: str | None = None,
                      header_proofs: list | None = None) -> dict[str, Any]:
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

        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc

        render = dict(cfg.get("render") or {})
        if body.get("replace") is True:
            render["ledgers"] = raw
        else:
            render["ledgers"] = _merge_legacy_ledgers(raw, render.get("ledgers"))

        try:
            from terminator.render.ledger_compose import validate_compositions
            from terminator.render.xlsx_ledger import configured_route_names

            from terminator.render.cross_ledger_route import validate_cross_ledger_layout
            from terminator.render.ledger_reconciliation import definitions_of, plan_rules
            from terminator.render.ledger_directory import business_sheet, worksheet_intro

            names = configured_route_names(render)
            validate_compositions(render["ledgers"], names, definitions_of(cfg))
            validate_cross_ledger_layout(cfg.get("report") or {}, render)
            plan_rules(render, definitions_of(cfg), names)
            for ledger in render["ledgers"].values():
                for sheet in ledger.get("sheets") or ():
                    option = business_sheet(sheet)
                    worksheet_intro(sheet, names)
                    if option.hidden and str(sheet.get("sheet_name") or "").strip()[:31].casefold() in names:
                        raise ValueError("挂在正文追加的工作表不能隐藏在业务目录中")

            def still_reviewed():
                verify_header_reviews(target, revision, raw, header_proofs)

            written = profiles_io.write_profile(target, {"render": render},
                                               before_replace=still_reviewed if header_proofs else None)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(400, f"写入失败: {exc}") from exc

        try:
            clear_profile_caches(keep_preview_results=True)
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

    def editor_fields(data: dict[str, Any], target: Path):
        try:
            fields = semantic_fields(data)
        except ValueError:
            fields = []
        try:
            candidates = query_fields(data, target)
            groups = group_fields(data, candidates)
        except (ValueError, TypeError, AttributeError):
            candidates, groups = [], []
        return fields, groups, candidates

    @app.get("/api/profiles/{name}/editor-context", response_model=responses.ProfileEditorContext)
    def get_editor_context(name: str) -> dict[str, Any]:
        """返回工作台的指标与字段候选。正文结构仍来自报告预览接口。"""
        target, cfg = read_profile_for_editor(name)
        data = cfg["data"]
        fields, groups, candidates = editor_fields(data, target)
        return {
            "parts": {
                "data": {key: data[key] for key in ("required_fields", "field_types", "connected_read_only") if key in data},
                "metrics": {"metrics": cfg["metrics"].get("metrics") or []},
            },
            "fields": fields,
            "groupFields": groups,
            "queryFields": candidates,
        }

    @app.get("/api/profiles/{name}", response_model=responses.ProfileDetail)
    def get_profile(name: str) -> dict[str, Any]:
        target, cfg = read_profile_for_editor(name)
        payload = profiles_io.profile_to_json(cfg, target)
        if local(cfg["data"]):
            payload["dataset"] = source_info(target, cfg["data"])
        payload["revision"] = _operation_version(target)
        fields, groups, candidates = editor_fields(cfg["data"], target)
        payload["queryFields"] = candidates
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
            if any(job["profile"] == name and job["status"] in report_jobs.ACTIVE for job in _jobs.values()):
                raise HTTPException(409, "报告正在运行，暂不能更改指标")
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
        return save_profile_fields(name, body)

    def save_profile_fields(name: str, body: dict[str, Any], *, formal: tuple[str, str] | None = None) -> dict[str, Any]:
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")
        if body.get("expectedRevision") is not None and body["expectedRevision"] != _operation_version(target):
            raise HTTPException(409, "正式版本已变化，重新打开报告核对草稿")
        with _jobs_lock:
            if any(job["profile"] == name and job["status"] in report_jobs.ACTIVE for job in _jobs.values()):
                raise HTTPException(409, "报告正在运行，暂不能更改字段定义")
            try:
                return write_fields(target, body.get("fields"), formal=formal)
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
            if any(job["profile"] == name and job["status"] in report_jobs.ACTIVE for job in _jobs.values()):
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

        expected = body.get("expectedRevision")
        if expected is not None:
            target = operations.target_for(PROFILES_DIR, name)
            validate_profile_files(target)
            if expected != _operation_version(target):
                raise HTTPException(409, "正式版本已变化，重新打开报告核对")
        previous, title, report = plan_title_change(target, body.get("title"), strict_files=expected is not None)
        if previous == title:
            return {"ok": True, "unchanged": True, "title": title}
        if expected is not None and expected != _operation_version(target):
            raise HTTPException(409, "正式版本已变化，重新打开报告核对")
        try:
            written = profiles_io.write_profile(target, {"report": report})
        except Exception as exc:
            raise HTTPException(400, f"写入失败: {exc}") from exc

        clear_profile_caches(keep_preview_results=True)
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
            current = read_profile(str(target))
            validate_binding(body, current["data"])
            parts = body["parts"] if isinstance(body.get("parts"), dict) else body
            if any(isinstance(parts.get(key), dict) for key in ("report", "render")):
                from terminator.render.cross_ledger_route import validate_cross_ledger_layout, validate_number_reference_changes

                effective = lambda key: parts[key] if isinstance(parts.get(key), dict) else (current.get(key) or {})
                validate_cross_ledger_layout(effective("report"), effective("render"))
                validate_number_reference_changes(current.get("report") or {}, current.get("render") or {},
                                                  effective("report"), effective("render"))
            if isinstance(parts.get("render"), dict):
                from terminator.render.evidence_paragraphs import validate_sections

                validate_sections(parts["render"], parts.get("metrics") or current.get("metrics") or {})
            written = profiles_io.write_profile(target, body)
        except Exception as exc:
            raise HTTPException(400, f"写入失败: {exc}") from exc
        try:
            clear_profile_caches(keep_preview_results=True)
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
            if module_name == "terms_nested":
                from terminator.api.nested_metric_edit import nested_params

                target = operations.target_for(PROFILES_DIR, req.profile)
                cfg = read_profile(str(target))
                old = next((item for item in cfg["metrics"].get("metrics", [])
                            if item.get("id") == metric.get("id") and item.get("module") == module_name), {})
                locked = {"base_filter", "sub_agg_name", "sub2_agg_name"}
                for key in locked:
                    if key in metric and metric[key] != old.get(key):
                        raise ValueError("旧筛选和结果名称只能原样试跑")
                    if key in old:
                        metric.setdefault(key, old[key])
                for key in ("sub_agg", "sub2_agg"):
                    if key in old:
                        metric.setdefault(key, old[key])
                try:
                    pool = selected_fields(cfg["data"])
                except ValueError:
                    pool = []
                metric = nested_params(metric, old, cfg["data"], allowed_fields=pool)
            if module_name == "history_compare" and "source_path" in metric and "history_items" not in metric:
                target = operations.target_for(PROFILES_DIR, req.profile)
                cfg = read_profile(str(target))
                saved = next((item for item in cfg["metrics"].get("metrics", [])
                              if item.get("id") == metric.get("id") and item.get("module") == module_name), {})
                if not saved or saved.get("source_path") != metric["source_path"]:
                    raise ValueError("请选择历史清单文件，试跑不接收新的服务端路径")
            plan = modules.preview_plan(req.profile, metric, profiles_dir=PROFILES_DIR)
            plan.require_complete()
        except (ValueError, TypeError, AttributeError, ProfileError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc

        if req.summaryInputsOnly:
            if module_name != "chapter_summary" or req.allowLLM or req.scopeRevision or req.trialFor:
                raise HTTPException(400, "脱敏输入预览仅用于章节摘要，不能同时批准调用模型或记录收据")
            try:
                with preview_progress.observe(PROFILES_DIR / req.profile, x_dat_preview_key, trial=True, request=request) as progress:
                    result = modules.run_metric_preview(
                        req.profile, metric, plan=plan, settings=runtime_settings.get_settings(),
                        summary_inputs_only=True, on_progress=progress,
                    )
            except PreviewCancelled as exc:
                raise HTTPException(409, str(exc)) from exc
            except Exception as exc:
                logger.info("Summary input preview unavailable (%s)", type(exc).__name__)
                raise HTTPException(400, "未取得真实摘要输入。请核对上游可否独立试跑及当前数据源。") from exc
            return {"mock": False, "data": result}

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
        except HTTPException:
            raise
        except Exception as exc:
            from terminator.analysis.metrics.standalone.duplicate_exact import DIAGNOSTICS
            from terminator.analysis.metrics.standalone.duplicate_intake import enabled as intake_enabled
            from terminator.analysis.metrics.standalone.duration_quality_cube import needs_observed_quality
            from terminator.analysis.metrics.standalone.similar_review import enabled as similar_review_enabled

            if (module_name == "history_compare" or local(plan.data) or plan.data.get("portable")
                    or plan.data.get("row_filters") or has_analysis(plan.metrics)
                    or any((item.get("module") == "duplicate_groups"
                                and (similar_review_enabled(item) or intake_enabled(item)
                                     or item.get("duplicate_joint_review") is True or item.get(DIAGNOSTICS) is True))
                           or (item.get("module") == "elapsed_duration_audit" and (needs_observed_quality(item) or item.get("duration_joint_review") is True))
                           or (item.get("module") == "topic_facts" and item.get("topic_text_review") is True)
                           for item in plan.metrics)):
                raise HTTPException(400, f"真实试跑失败：{_describe_failure(exc)}") from exc
            return {"mock": True, "error": str(exc), "data": mock_data.metric_preview(module_name, metric)}
        coverage = result.pop("_preview_coverage", None) if module_name == "terms_distribution" else None
        trial_id = trial_context.record(
            req.profile, req.trialFor, plan, result, coverage, live,
        ) if req.trialFor else None
        return {"mock": False, "data": result, "trialId": trial_id,
                "result_schema": modules.describe(module_name, metric, result)}

    @app.post("/api/profiles/{name}/ledgers/dry-run", response_model=responses.LedgerPreview)
    def dry_run_ledgers(name: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        """按 config 中的台账草稿取数，按 limit 返回各工作表的预览行。检查每张表的错误信息，不写入工作簿。"""
        target = PROFILES_DIR / name
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {name}")

        config = body.get("config")
        if not isinstance(config, dict) or not config:
            raise HTTPException(400, "config 必须是非空的台账配置对象")

        mode = body.get("headerReviewMode")
        expected = body.get("profileRevision")
        if mode is not None and (mode not in ("snapshot", "live", "verify") or not isinstance(expected, str)
                                 or len(config) > 100 or any(not isinstance(spec, dict)
                                 or not isinstance(spec.get("sheets"), list) or len(spec["sheets"]) != 1
                                 or not isinstance(spec["sheets"][0], dict)
                                 or any(option in spec["sheets"][0] for option in ("compose", "table_display", "nested", "group_by"))
                                 for spec in config.values())):
            raise HTTPException(400, "批建预检只接收本次明确确认的普通工作表")
        review_key = body.get("reviewKey")
        if mode == "live" and (not isinstance(review_key, str) or not re.fullmatch(r"[a-f0-9]{32}", review_key)):
            raise HTTPException(400, "需先明确确认实时试跑")

        try:
            limit = int(body.get("limit") or 5)
        except (TypeError, ValueError):
            limit = 5
        limit = max(1, min(limit, 50))

        try:
            cfg = read_profile(str(target))
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc
        from terminator.render.ledger_compose import composed_rows, plan_composition, workbook_sources
        from terminator.render.ledger_directory import SheetAudit
        from terminator.render.xlsx_ledger import compose_source_projection, configured_route_names, preview_sheet

        metric_defs = {
            str(m.get("id")): m
            for m in ((cfg.get("metrics") or {}).get("metrics") or [])
            if isinstance(m, dict) and m.get("id")
        }

        basis = None
        cached: dict[str, Any] = {}
        replacements = set()
        if mode is not None:
            from terminator.api.ledger_header_review import validate_replacements

            render = cfg.get("render") or {}
            validate_replacements(render, config)
            replacements = config.keys() & (render.get("ledgers") or {}).keys()
            basis, store, key = header_basis(target, cfg, expected)
            if mode == "verify":
                token = body.get("headerReviewToken")
                if not isinstance(token, str):
                    raise HTTPException(409, "批建预检不存在，请重新核对")
                header_reviews.check(target, basis, config, token)
                return {"profile": name, "limit": 0, "sheets": [], "headerReviewMode": mode}
            if basis:
                cached = store.load(key) or {}

        snap = None
        if mode != "snapshot" and local(cfg["data"]):
            try:
                snap = dataset.current(target, cfg["data"])
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        sheets_out: list[dict[str, Any]] = []
        fallback_note: dict[str, str] = {}
        data_cache: dict[str, Any] = {}
        reused: set[str] = set()
        ran: set[str] = set()

        available = workbook_sources(config)
        routed = configured_route_names(cfg.get("render"))

        def get_metric(metric_id):
            metric_def = metric_defs.get(metric_id)
            if not metric_def or not metric_def.get("module"):
                return {"_error": f"找不到指标 {metric_id} 或指标没有 module 定义"}
            if mode:
                if isinstance(cached.get(metric_id), dict) and not cached[metric_id].get("_error"):
                    reused.add(metric_id)
                    return cached[metric_id]
                if not basis:
                    return {"_error": "无法核实当前数据修订，不能用于已确认的批建映射"}
                if mode == "snapshot":
                    return {"_error": "没有当前已核实快照；可明确发起一次实时试跑"}
            if metric_id not in data_cache:
                try:
                    module_name = str(metric_def.get("module") or "")
                    schema = modules.module_schema(module_name)
                    if schema and schema.get("requires_llm"):
                        data_cache[metric_id] = {
                            "_error": f"「{metric_id}」需要调用大模型，不在试跑范围内"
                        }
                    else:
                        ran.add(metric_id)
                        data_cache[metric_id] = modules.run_metric_preview(
                            name, metric_def, profile_config=cfg, **({"snapshot": snap} if snap else {}),
                            **({"on_progress": progress} if progress else {}),
                        )
                except PreviewCancelled:
                    raise
                except Exception as exc:
                    if mode or requires_real(cfg):
                        data_cache[metric_id] = {"_error": _describe_failure(exc)}
                    else:
                        fallback = mock_data.metric_preview(str(metric_def.get("module") or ""), metric_def)
                        data_cache[metric_id] = fallback
                        fallback_note[metric_id] = f"数据源不可达，以下为示例数据：{exc}"
            return data_cache[metric_id]

        with preview_progress.observe(target, review_key if mode == "live" else None, request=request) as progress:
            for ledger_key, spec in config.items():
                if not isinstance(spec, dict):
                    sheets_out.append({"ledger": ledger_key, "error": "台账配置必须是对象"})
                    continue
                metric_id = str(spec.get("metric") or "").strip()
                data = None
                for i, sheet_spec in enumerate(spec.get("sheets") or []):
                    if not isinstance(sheet_spec, dict):
                        continue
                    is_composed = "compose" in sheet_spec
                    metric = "多表合并" if is_composed else metric_id
                    requested = str(sheet_spec.get("sheet_name") or sheet_spec.get("title") or ledger_key)
                    audit = SheetAudit(requested, metric, preview=True)
                    mock_metrics = set()
                    try:
                        if is_composed:
                            plan = plan_composition(sheet_spec, available, routed)
                            header, rows = composed_rows(sheet_spec, plan, get_metric, compose_source_projection, audit)
                            mock_metrics = {source.metric for source in plan.sources if source.metric in fallback_note}
                        else:
                            if data is None:
                                data = get_metric(metric_id)
                            if isinstance(data, dict) and "_error" in data:
                                raise ValueError(data["_error"])
                            header, rows = preview_sheet(data, sheet_spec, audit)
                            if ledger_key in replacements and not audit.column_error:
                                if (audit.source != str(sheet_spec.get("rows") or "").strip() or not audit.available
                                        or any(check["missing"] >= audit.available for check in audit.column_checks)):
                                    audit.column_error = "原行集没有返回可核对的列键，不能据此替换现有表"
                            if metric_id in fallback_note:
                                mock_metrics.add(metric_id)
                    except PreviewCancelled:
                        raise
                    except Exception as exc:
                        sheets_out.append({"ledger": ledger_key, "metric": metric, "sheetIndex": i,
                                           "sheetName": requested, "error": f"取数失败: {exc}"})
                        continue
                    sheets_out.append({
                        "ledger": ledger_key, "metric": metric, "sheetIndex": i, "sheetName": requested,
                        **({"header": header, "rows": rows[:limit], "truncated": len(rows) > limit} if not mode else {}),
                        "totalRows": len(rows),
                        "scopeNote": "；".join(filter(None, (audit.limit_note, *audit.notes))),
                        **({"exportScope": {
                            "source": audit.source, "returned": audit.returned,
                            "filtered": audit.available if audit.returned is not None else None,
                            "remaining": audit.remaining, "upstream": audit.upstream,
                            "implicitLimit": audit.implicit_limit,
                            "canExpand": audit.can_expand and not mock_metrics and not audit.column_error,
                        }} if audit.upstream else {}),
                        **({"columnChecks": audit.column_checks} if audit.column_checks else {}),
                        **({"columnError": audit.column_error} if audit.column_error else {}),
                        **({"mock": True, "mockReason": "；".join(fallback_note[mid] for mid in sorted(mock_metrics))}
                           if mock_metrics else {}),
                    })

        if not mode:
            return {"profile": name, "limit": limit, "sheets": sheets_out}
        reviewed = {"profile": name, "limit": 0, "sheets": sheets_out, "headerReviewMode": mode}
        if basis and all(not (row.get("error") or row.get("columnError") or row.get("mock"))
                         and (row.get("exportScope") or {}).get("returned") is not None for row in sheets_out):
            current, _, _ = header_basis(target, read_profile(str(target)), expected)
            if current != basis:
                raise HTTPException(409, "数据在预检期间发生变化，请重新核对")
            reviewed["headerReviewToken"] = header_reviews.issue(target, basis, config)
        logger.info("ledger header review mode=%s sheets=%d reused_metrics=%d tried_metrics=%d verified=%s",
                    mode, len(sheets_out), len(reused), len(ran), "headerReviewToken" in reviewed)
        return reviewed

    def read_saved_chat_layout(name: str, conversation: str) -> list[dict]:
        try:
            rows = receipts.saved_layout(name, conversation)
            if not rows:
                return []
            target = operations.target_for(PROFILES_DIR, name)
            return chat_saved_layout.current_records(rows, read_profile(str(target))["report"])
        except (OSError, ValueError, sqlite3.Error, HTTPException, ProfileError, yaml.YAMLError):
            return []

    app.include_router(chat_router(PROFILES_DIR, read_saved_chat_layout))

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
            # Snapshot before reading so concurrent writes cannot make stale
            # configuration look current. This request never clears other profiles.
            config_stamp = _profile_config_snapshot(str(target))
            cfg = read_profile(str(target))
            from terminator.api.profile_sources import verify_saved_source

            if not mock:
                verify_saved_source(cfg["data"])
            spec = report_spec_from_profile(cfg)
            requirements = metric_requirements_from_profile(cfg)
            strict = requires_real(cfg)
            source_revision = _preview_revision(target, cfg["data"], config_stamp)
        except ProfileError as exc:
            raise HTTPException(400, str(exc)) from exc
        except (OSError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError) as exc:
            raise HTTPException(400, "方案配置无法读取，请检查配置后重试") from exc

        def inputs_current() -> bool:
            try:
                return source_revision == _preview_revision(target, cfg["data"])
            except (OSError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError):
                return False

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
        render = cfg.get("render") or {}
        templates = render.get("content_templates") or {}
        section_cfg = templates.get("sections") or {}

        store = ResultStore(target, cfg, requirements, runtime_settings.get_settings())

        fetched_at: float | None = None
        fallback_fingerprint = "fallback:" + source_revision

        def preview_fingerprint(key: ResultKey) -> str:
            # The receipt covers the verified calculation inputs; presentation-only
            # changes do not invalidate its values or their original fetch time.
            return "verified:" + (key.canvas or key.legacy)

        def cached_result(key: ResultKey | None = None):
            nonlocal fetched_at
            if key is None and store.path.is_file():
                key = store.key(snapshot=snap)
            if not key:
                cached, fallback, _ = preview_cache.get_stamped(target, fingerprint=fallback_fingerprint)
                return (cached, True) if fallback and not structure_only else (None, False)
            fingerprint = preview_fingerprint(key)
            cached, fallback, fetched_at = preview_cache.get_stamped(
                target, fingerprint=fingerprint, fallback_fingerprint=fallback_fingerprint,
            )
            if cached is not None and not fallback:
                return cached, False
            restored, fetched_at = store.load_stamped(key)
            if restored is not None:
                logger.info("Restored %d preview metrics from disk", len(restored))
                preview_cache.put(target, restored, fingerprint=fingerprint, fetched_at=fetched_at)
                return restored, False
            return (cached, True) if fallback and not structure_only else (None, False)

        def reuse_cached(results: dict[str, Any], fallback: bool):
            reason = "上次真实分析失败，这份是缓存下来的示例数据（一分钟内有效）" if fallback else None
            return results, fallback, reason

        worker = getattr(request.app.state, "preview_worker", None)
        preview_reused = False
        reuse_key = None
        if mock_data.story_matches(cfg, profile):
            metric_results = mock_data.profile_metrics(cfg, profile_name=profile)
            is_mock, mock_reason = True, "方案自带的虚构数据，不读取外部数据源"
        elif structure_only:
            # Open/save may restore results, but must not start analysis or trust
            # a process-only fingerprint when the current source is unverifiable.
            reuse_key = store.key() if reuse and store.path.is_file() else None
            cached, fallback = cached_result(reuse_key) if reuse_key else (None, False)
            preview_reused = cached is not None and not fallback
            if worker and not preview_reused:
                worker.prepare(cfg, store.required.ids)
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
                        preview_cache.put(target, metric_results, fallback=True, fingerprint=fallback_fingerprint)
                    else:
                        try:
                            # Keep preview distinct from a formal run: no model analysis.
                            result_key = store.key(snapshot=snap)
                            options: dict[str, Any] = {"snapshot": snap} if snap else {}
                            if progress is not None:
                                options["on_progress"] = progress
                            if worker and progress and worker.prepare(cfg, requirements.ids):
                                metric_results = worker.analyze(str(target), runtime_settings.get_settings(), snap, progress)
                            else:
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
                            preview_cache.put(target, metric_results, fallback=True, fingerprint=fallback_fingerprint)
                        else:
                            if not inputs_current():
                                raise HTTPException(409, "数据或配置已更新，请重新取数")
                            stamped = store.save(result_key, metric_results)
                            fetched_at = stamped or time.time()
                            if result_key and stamped is not None:
                                preview_cache.put(target, metric_results,
                                                  fingerprint=preview_fingerprint(result_key), fetched_at=stamped)

        from terminator.config.fact_references import finding_metric_ids, prose_metric_ids
        from terminator.render.table_section import block_prose_preview
        from terminator.render.finding_references import chapter_reference_titles, finding_preview, numbered_references

        numbering_conf = (render.get("docx") or {}).get("numbering") or {}
        numbering_enabled = bool(numbering_conf.get("enabled")) if isinstance(numbering_conf, dict) else False
        preview_fetched = not structure_only or preview_reused or is_mock
        prose_config = {**templates, "_number_display": render.get("number_display")}

        def block_metric(metric_id: str):
            data = metric_results.get(metric_id) if metric_id else None
            if data is None and metric_id and (is_mock or structure_only and not preview_reused and not strict):
                data = mock_data.metric_by_id(metric_id, profile_name=profile)
            return data

        from terminator.render.cross_ledger_route import evidence_sheets
        evidence_sheet_names = evidence_sheets(templates.get("sections") or {}, block_metric)

        def finding_data(block: dict[str, Any], titles: dict) -> dict:
            return {"_findingPreview": finding_preview(block, block_metric,
                        display=render.get("number_display"), fetched=preview_fetched,
                        preview_titles=titles, numbering_enabled=numbering_enabled)}

        def build_block_entry(block: dict[str, Any], titles: dict, *, nested: bool = False) -> dict[str, Any]:
            btype = str(block.get("type", "table"))
            metric_id = str(block.get("metric") or "")
            if btype == "row":
                children = [build_block_entry(child, titles, nested=True) for child in block.get("blocks") or [] if isinstance(child, dict)]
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
            data = block_metric(metric_id)
            is_sample = data is not None and ((structure_only and not preview_reused) or (btype == "chart" and is_mock))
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
            if btype == "evidence_paragraphs":
                from terminator.render.evidence_paragraphs import preview as evidence_preview

                entry["data"] = {**(data or {}), "_evidenceParagraphs": evidence_preview(
                    block, data or {}, fetched=preview_fetched and not is_mock,
                    display=render.get("number_display"), titles=titles, numbering_enabled=numbering_enabled,
                    auxiliary=block_metric(str(block.get("aux_evidence_metric") or "")) if block.get("aux_evidence_metric") else None,
                    sheets=evidence_sheet_names)}
            if btype == "findings":
                entry["data"] = {**(data or {}), **finding_data(block, titles)}
                if structure_only and not preview_reused and not strict:
                    ids = [str(item.get("metric") or "") for item in block.get("items") or []
                           if isinstance(item, dict)]
                    is_sample |= any(block_metric(mid) is not None for mid in (*ids, *finding_metric_ids(block)))
            if btype in ("text", "template"):
                text = str(block.get("text") or "")
                refs = numbered_references(text, preview_titles=titles, numbering_enabled=numbering_enabled)
                if refs["values"]:
                    entry["data"] = {**(data or {}), "_numberedReferences": {"source": text, "values": refs["values"], "issues": refs["issues"]}}
            prose = block_prose_preview(block, data or {}, metric_results, prose_config, block_metric,
                                        titles=titles, numbering_enabled=numbering_enabled, fetched=preview_fetched)
            if prose:
                entry["data"] = {**(entry["data"] or {}), "_prosePreview": prose}
                if structure_only and not preview_reused and not strict:
                    is_sample |= any(block_metric(mid) is not None for mid in prose_metric_ids(block))
            if not nested and btype == "chart" and block.get("chart_type") == "heat" and isinstance(data, dict):
                from terminator.render.docx_style import DocxConfig, chart_paper
                from terminator.render.matrix_chart import WORD_MODES, view, word_block_plan
                from terminator.render.word_pagination import policies

                options = block.get("chart_options") or {}
                mode = options.get("word_matrix_mode") if isinstance(options, dict) else None
                if isinstance(mode, str) and mode in WORD_MODES:
                    saved = DocxConfig.from_profile(cfg)
                    layout = policies(block)
                    grouped = layout.get("figure_group")
                    lead = prose.get("lead", {}).get("text", "") if grouped else ""
                    note = prose.get("note", {}).get("text", "") if grouped and not layout.get("note") else ""
                    plan = word_block_plan(view(data, block), block, chart_paper(saved), lead=lead,
                                           note="注：" + note if note else "")
                    hint = plan.note if saved.charts else "当前没有启用 Word 图表。"
                    if saved.template and not saved.orientation:
                        hint += " 模板可能改变纸张方向；以下载的 Word 为准。"
                    entry["data"] = {**(entry["data"] or {}),
                                     "_wordMatrixLayout": {"count": len(plan.panels) if saved.charts else 0,
                                                           "note": hint.strip()}}
            if btype == "table" and is_local and not is_mock and (not structure_only or preview_reused) and isinstance(data, dict):
                option = details.describe(target, cfg, block, data, source_revision)
                if option:
                    entry["data"] = {**entry["data"], "_tableDetail": option}
            if is_sample:
                entry["sample"] = True
            return entry

        from terminator.render.chapter_overview import overview_preview, overview_values

        chapter_overviews = templates.get("chapter_overviews") or {}
        verified_values = not is_mock and (not structure_only or preview_reused)
        overview_results = metric_results if verified_values else {}
        values = overview_values(overview_results)
        chapters = []
        for ch in spec.chapters:
            sections = []
            titles = chapter_reference_titles([section_cfg.get(sec.id) or {} for sec in ch.sections
                                               if sec.renderer == "table_section"])
            for sec in ch.sections:
                sec_conf = section_cfg.get(sec.id) or {}
                blocks = [build_block_entry(block, titles) for block in sec_conf.get("blocks") or [] if isinstance(block, dict)]
                findings = sec_conf.get("findings") or None
                legacy_data = finding_data(findings, titles) if findings else None
                if legacy_data is not None and structure_only and not preview_reused and not strict:
                    ids = [row["metric"] for row in legacy_data["_findingPreview"]]
                    legacy_data["_sample"] = any(block_metric(mid) is not None for mid in (*ids, *finding_metric_ids(findings)))
                sections.append(
                    {
                        "id": sec.id,
                        "title": sec.title,
                        "headingTitle": sec.heading_title,
                        "legacyTitle": sec.legacy_title,
                        "renderer": sec.renderer,
                        "metrics": list(sec.metrics),
                        "intro": sec_conf.get("intro") or "",
                        "findings": findings,
                        "findingsData": legacy_data,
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
                    "overviewPreview": overview_preview(overview, overview_results.get,
                                                        display=render.get("number_display"), fetched=verified_values),
                    "sections": sections,
                }
            )

        if not inputs_current() or (preview_reused and store.key() != reuse_key):
            raise HTTPException(409, "数据或配置已更新，请重新取数")
        return {
            "profile": profile,
            "mock": is_mock,
            "dataset": info,
            "sourceRevision": source_revision,
            "previewReused": preview_reused,
            "previewFetchedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(fetched_at))
            if not is_mock and fetched_at is not None else None,
            # 为什么是 mock —— 前端拿它显示提示，用户不必靠运气判断数据真假。
            # 真实分析成功时这里是 None，前端就没有任何理由弹提示。
            "mock_reason": None if not is_mock else mock_reason,
            "title": _report_display_title(cfg, profile),
            "outputs": (cfg.get("report") or {}).get("outputs") or {},
            "theme": render.get("theme") or {},
            "numberDisplay": render.get("number_display"),
            "columnNotes": render.get("column_notes") or {},
            "overviewValues": values,
            "chapters": chapters,
        }


    def resume_basis(target: Path):
        implementation = report_resume.implementation()
        if not implementation:
            return None
        source = read_profile(str(target))["data"]
        if not local(source):
            return None
        version = dataset.current(target, source)
        stamp = version.path.stat()
        return operations.digest([_operation_version(target), implementation, stamp.st_size, stamp.st_mtime_ns])

    @app.post("/api/reports/run", response_model=ReportRunResponse)
    def run_report(req: ReportRunRequest, request: Request, response: Response) -> dict[str, Any]:
        return schedule_report(req, request, response)

    def schedule_report(req: ReportRunRequest, request: Request, response: Response,
                        operation: str | None = None, expected_revision: str | None = None,
                        *, force_recompute: bool = False) -> dict[str, Any]:
        target = operations.target_for(PROFILES_DIR, req.profile)
        if not target.is_dir():
            raise HTTPException(404, f"profile 不存在: {req.profile}")
        import uuid

        job_id = operation[:12] if operation else uuid.uuid4().hex[:12]
        cfg = read_profile(str(target))
        source = cfg["data"]
        from terminator.api.profile_sources import verify_saved_source
        from terminator.render.config_validation import has_word_output, validate_render
        from terminator.render.cross_ledger_route import validate_cross_ledger_layout

        try:
            validate_render(cfg.get("render") or {}, check_word=has_word_output(cfg))
            validate_cross_ledger_layout(cfg.get("report") or {}, cfg.get("render") or {})
            from terminator.render.evidence_paragraphs import validate_sections

            validate_sections(cfg.get("render") or {}, cfg.get("metrics") or {})
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        verify_saved_source(source)
        if local(source) and not dataset.versions(target, source):
            raise HTTPException(400, "请先导入本地数据，再生成正式报告")
        from terminator.business_rules import RuleExecutionScope, observed_rules, period_of, rule_state_revision

        config_stamp=_profile_config_snapshot(str(target))
        rules=tuple(observed_rules(target))
        rule_stamp=rule_state_revision(target,rules)
        if rule_stamp!=(config_stamp.get("business_rules") or ("",0,0,""))[3]:
            raise HTTPException(409,"确认时业务规则变化，请重新核对")
        if expected_revision and expected_revision!=operations.digest([
                target.name,config_stamp,runtime_settings.get_settings().model_dump(mode="json")]):
            raise HTTPException(409,"方案或已确认的业务规则已变化，请重新核对")
        rule_scope=RuleExecutionScope(target,period_of(source,req.startDate,req.endDate),rules)
        owner, cookie = report_jobs.Owner.create(request)
        source_scope = report_jobs.source_scope(target, source)
        try:
            basis = (resume_basis(target) if report_resume.eligible(cfg, metric_requirements_from_profile(cfg), rules)
                     else None)
        except (OSError, ValueError, KeyError, TypeError):
            basis = None
        with _jobs_lock:
            if job_id in _jobs or any(
                j["profile"] == req.profile and j["status"] in report_jobs.ACTIVE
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
                "configStamp": config_stamp,
                "_businessRuleScope": rule_scope,
                "_reportOwner": owner,
                "_reportSourceScope": source_scope,
                "_forceRecompute": force_recompute,
            }
            job = _jobs[job_id]
            journal = None
            try:
                journal = report_resume.Journal(REPO_ROOT, job_id)
                journal.create(job, req.startDate, req.endDate, basis)
            except (OSError, ValueError, sqlite3.Error, report_resume.ReceiptError, report_resume.Busy):
                if journal is not None:
                    if journal.meta:
                        try:
                            journal.discard()
                        except OSError:
                            journal.close()
                    else:
                        journal.close()
                logger.warning("report job=%s cannot store initial recovery receipt", job_id)
            else:
                job["_resume"] = journal
        submit_report(job_id, target, req.startDate, req.endDate, operation)
        owner.set_cookie(request, response, job_id, cookie)
        return {"jobId": job_id}

    def submit_report(job_id, target, start, end, operation):
        def run_once():
            try:
                _run_report_job(job_id, str(target), start, end)
            finally:
                if operation:
                    with _jobs_lock:
                        job = _jobs[job_id]
                        finished = job["status"] == "done"
                        result = {"jobId": job_id, "outputs": len(job["outputs"]), "mock": job.get("mock", False),
                                  "findingGaps": len(job.get("findingReview", {}).get("missing", [])),
                                  "reportStatus": job["status"]}
                    receipts.change(operation, "done" if finished else "failed", result, "running")

        try:
            _execd.submit(run_once)
        except Exception:
            with _jobs_lock:
                failed = _jobs.pop(job_id, {})
            if failed.get("_resume"):
                failed["_resume"].close()
            raise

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
            "findingReview": job.get("findingReview"),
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

    @app.put("/api/profiles/{name}/report-month", response_model=ReportMonthResponse)
    def save_report_month(name: str, body: ReportMonthRequest) -> dict[str, Any]:
        from terminator.api.report_period import month_candidates, month_field
        from terminator.data.es_client import create_es_client

        target = operations.target_for(PROFILES_DIR, name)
        validate_profile_files(target)
        desired = body.month
        if not re.fullmatch(r"[0-9]{4}(?:0[1-9]|1[0-2])", desired):
            raise HTTPException(422, "只能选择真实数据里已有的月份")
        before = body.expectedRevision
        if not before or before != _operation_version(target):
            raise HTTPException(409, "正式方案已变化，请重新打开生成确认")
        cfg = read_profile(str(target))
        data = cfg["data"]
        if mock_data.story_matches(cfg, name) or not month_field(data):
            raise HTTPException(422, "此方案不开放通过生成确认修改本期")
        with _jobs_lock:
            if any(job["profile"] == name and job["status"] in report_jobs.ACTIVE for job in _jobs.values()):
                raise HTTPException(409, "报告正在运行，暂不能更改本期")
        settings = runtime_settings.get_settings()
        try:
            with create_es_client(settings) as es:
                available = month_candidates(data, settings.es_index, es)
        except Exception:
            raise HTTPException(503, "当前无法核对真实数据的月份，请稍后重试") from None
        if desired not in available:
            raise HTTPException(409, "所选月份不在当前已核实的范围，请重新选择")
        if before != _operation_version(target):
            raise HTTPException(409, "正式方案已变化，请重新打开生成确认")
        if str(data.get("target_month") or "") != desired:
            original = data.get("target_month")
            value = int(desired) if isinstance(original, int) and not isinstance(original, bool) else desired
            source = _find_config_file(target, "data")
            if source is None:
                raise HTTPException(409, "方案已变化，请重新打开生成确认")
            # Read the persisted part, not read_profile()'s transient metric corrections.
            raw = _load_config_file(source)
            profiles_io.write_profile(target, {"data": {**raw, "target_month": value}})
            clear_profile_caches()
        return {"ok": True, "month": desired, "revision": _operation_version(target)}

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

        try:
            is_local = local(data_cfg)
        except ValueError as exc:
            raise HTTPException(403 if data_cfg.get("connected_read_only") is True else 400, str(exc)) from None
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
                try:
                    matched = execute(primary_query({"data_profile": data_cfg}), "source_check", snap)["total"]
                except ValueError as exc:
                    raise HTTPException(400, f"本地数据范围无法核对：{exc}") from exc
        elif not story and reachable and index_name:
            from terminator.data.es_client import create_es_client

            try:
                with create_es_client() as es:
                    from terminator.api.profile_sources import verify_saved_source

                    verify_saved_source(data_cfg, es)
                    index_exists = bool(es.options(request_timeout=0.6, max_retries=0).indices.exists(index=index_name))
                    if index_exists and includeStats and requires_real(cfg):
                        from terminator.analysis.portable.elasticsearch import ElasticAnalysis

                        query = primary_query({"data_profile": data_cfg})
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
            except HTTPException:
                raise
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
        month_data = {}
        if includeStats and not story and reachable and not is_local:
            from terminator.api.report_period import month_candidates, month_field
            if month_field(data_cfg):
                from terminator.data.es_client import create_es_client

                settings = runtime_settings.get_settings()
                try:
                    with create_es_client(settings) as es:
                        month_data = {"reportMonths": month_candidates(data_cfg, settings.es_index, es)}
                except Exception:
                    month_data = {"reportMonthsUnavailable": True}
        if includeStats:
            from statistics import median
            from terminator.report_timing import measured_durations, useful_timing_range

            with _jobs_lock:
                live_jobs = [dict(j) for j in _jobs.values() if j.get("profile") == name and j.get("status") == "done"]
            try:
                completed = measured_durations(REPO_ROOT / "outputs", name, _report_timing_scope(target), live_jobs)
            except (OSError, ValueError, RuntimeError):
                completed = []
            generation_work = None
            if not story and reachable and index_exists:
                try:
                    from terminator.agent_core import TerminatorAgent

                    agent = TerminatorAgent(runtime_settings.get_settings())
                    if is_local:
                        from terminator.data.link_sources import auxiliary_current

                        agent.snapshot = snap
                        agent.aux_snapshot = auxiliary_current(target, data_cfg)
                        agent.aux_pinned = True
                    else:
                        from terminator.report_es_archive import Capture

                        agent.archive_order_capture = Capture.prepare(target, REPO_ROOT / "data", cfg, None, None)
                    generation_work = agent.inspect_generation(cfg)
                except (ProfileError, OSError, ValueError, TypeError):
                    logger.info("generation plan unavailable profile=%s", name)
            if generation_work is not None:
                llm_metrics = [item["metric"] for item in generation_work if item["model"]]
            stats = {
                "matchedRows": matched,
                "resumableMetrics": sum(item["work"] == "reuse" for item in generation_work or ()),
                **({"generationWork": generation_work} if generation_work is not None else {}),
                "estimatedSeconds": max(1, round(median(completed))) if completed else None,
                "timingSamples": len(completed),
                "timingRangeSeconds": useful_timing_range(completed),
            }

        return {
            "ok": True,
            "engine": engine_of(data_cfg),
            "readOnly": data_cfg.get("connected_read_only") is True,
            "targetMonth": month if re.fullmatch(r"[0-9]{6}", month := str(data_cfg.get("target_month") or "")) else None,
            "filterCount": len(data_cfg.get("row_filters") or []),
            **({"dataset": info} if info else {}),
            **stats,
            **month_data,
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

        from terminator.api.metric_check import run_preflight

        return run_preflight(str(target))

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
                    "findingGaps": len(job.get("findingReview", {}).get("missing", [])),
                    "error": job.get("error"),
                }
                for job in _jobs.values()
                if job.get("profile") == profile
            ]
        items.sort(key=lambda item: item.get("createdAt") or 0, reverse=True)
        return {"ok": True, "jobs": items[:capped]}

    def report_job_snapshot(job: dict, request: Request) -> dict:
        owner = job.get("_reportOwner")
        result = {key: value for key, value in job.items()
                  if not key.startswith("_") and key not in ("configStamp", "timing")}
        result["logs"] = list(job["logs"])
        if (resume := job.get("_resume")) is not None and resume.meta:
            result["completedStages"] = list(resume.meta["stages"])
        result["canCancel"] = bool(owner and job["status"] in ("queued", "running")
                                   and owner.matches(request, job["id"]))
        return result

    def recovery(job_id: str, request: Request):
        try:
            journal = report_resume.Journal(REPO_ROOT, job_id)
            meta = journal.peek()
            if not meta:
                raise report_resume.ReceiptError("不存在断点")
            owner = report_jobs.Owner(meta["signature"], meta["principal"])
            if not owner.matches(request, job_id):
                raise report_resume.ReceiptError("不存在断点")
            return journal, meta, owner
        except (KeyError, TypeError, OSError, report_resume.ReceiptError):
            raise HTTPException(404, "找不到可恢复的报告任务") from None

    def resume_state(journal, meta, *, live=False, reason=None):
        status = {"cancelled": "cancelled", "done": "done"}.get(meta["status"], "running" if live else "interrupted")
        completed = list(meta["stages"]) if status == "interrupted" else []
        stage = completed[-1] if completed else "profile"
        from terminator.progress import percent_for, stage_label

        return {"id": journal.id, "profile": meta["profile"], "status": status, "canCancel": False,
                "completedStages": completed, "canResume": status == "interrupted" and bool(completed) and not reason,
                **({"resumeReason": reason} if reason else {}), "stage": stage, "stageLabel": stage_label(stage),
                "progress": percent_for(stage), "logs": [], "outputs": [], "error": None,
                "createdAt": meta["createdAt"], "finishedAt": None, "stale": False, "staleReason": None}

    def restart_guard(meta):
        target = operations.target_for(PROFILES_DIR, meta["profile"])
        cfg = read_profile(str(target))
        from terminator.api.profile_sources import verify_saved_source

        verify_saved_source(cfg["data"])
        if report_jobs.source_scope(target, cfg["data"]) != meta["scope"] or resume_basis(target) != meta["basis"]:
            raise HTTPException(409, "方案、数据版本或授权已变化，不能复用断点，请重新开始")
        from terminator.business_rules import observed_rules

        if not report_resume.eligible(cfg, metric_requirements_from_profile(cfg), tuple(observed_rules(target))):
            raise HTTPException(409, "当前数据来源或统计范围不支持此断点，请重新开始")
        return target, cfg

    def committed_output(job_id):
        from terminator.report_history import read_manifest

        return any((read_manifest(path) or {}).get("job_id") == job_id for path in
                   (REPO_ROOT / "outputs").glob(f"report_*-{job_id}") if path.is_dir() and not path.is_symlink())

    @app.get("/api/reports/jobs/{job_id}", response_model=responses.ReportJob)
    def get_job(job_id: str, request: Request) -> dict[str, Any]:
        with _jobs_lock:
            original = _jobs.get(job_id)
            if original:
                job = dict(original)
                result = report_job_snapshot(job, request)
        if not original:
            journal, meta, _ = recovery(job_id, request)
            if committed_output(job_id):
                return resume_state(journal, {**meta, "status": "done"},
                                    reason="成品已经发布，可从历史报告下载")
            try:
                journal.try_lease()
            except report_resume.Busy:
                return resume_state(journal, meta, live=True)
            except (OSError, sqlite3.Error, report_resume.ReceiptError):
                raise HTTPException(404, "找不到可恢复的报告任务") from None
            else:
                journal.close()
            reason = None
            if meta["status"] == "working" and meta["basis"] is None:
                reason = "当前来源不能核实可续用的统计；请重新开始"
            elif meta["status"] == "working":
                try:
                    restart_guard(meta)
                except (HTTPException, OSError, ValueError, ProfileError):
                    reason = "原方案、数据版本或读取权限无法核实，只能重新开始"
            return resume_state(journal, meta, reason=reason)
        stale, stale_reason = _job_staleness(job)
        return {**result, "stale": stale, "staleReason": stale_reason}

    @app.post("/api/reports/jobs/{job_id}/resume", response_model=responses.ReportJob)
    def resume_job(job_id: str, choice: ReportResumeRequest, request: Request, response: Response) -> dict[str, Any]:
        journal, _, owner = recovery(job_id, request)
        handoff = False
        try:
            journal.try_lease()
            journal.meta = meta = journal.peek()
            if meta is None or meta["status"] != "working" or committed_output(job_id):
                raise HTTPException(409, "任务已结束，没有可续接的断点")
            if choice.mode in ("discard", "restart"):
                journal.set_status("cancelled")
                if choice.mode == "restart":
                    try:
                        new_id = schedule_report(ReportRunRequest(profile=meta["profile"], startDate=meta["start"],
                                                                 endDate=meta["end"]), request, response,
                                                 force_recompute=True)["jobId"]
                    except Exception:
                        journal.set_status("working")
                        raise
                try:
                    journal.clear_staging(REPO_ROOT)
                    journal.discard()
                except (OSError, report_resume.ReceiptError):
                    logger.warning("report job=%s failed to clean an abandoned recovery directory", job_id)
                if meta["operation"]:
                    try:
                        receipts.change(meta["operation"], "failed",
                                        {"jobId": job_id, "outputs": 0, "reportStatus": "cancelled"}, "running")
                    except (OSError, sqlite3.Error):
                        logger.warning("report job=%s could not record an abandoned operation", job_id)
                if choice.mode == "restart":
                    with _jobs_lock:
                        new = report_job_snapshot(_jobs[new_id], request)
                    return {**new, "stale": False, "staleReason": None}
                return resume_state(journal, meta)
            if not meta["stages"]:
                raise HTTPException(409, "上次没有完成可复用的阶段，请重新开始")
            target, cfg = restart_guard(meta)
            journal.verify()
            journal.clear_staging(REPO_ROOT)
            from terminator.business_rules import RuleExecutionScope, period_of

            scope = RuleExecutionScope(target, period_of(cfg["data"], meta["start"], meta["end"]), ())
            config_stamp = _profile_config_snapshot(str(target))
            with _jobs_lock:
                if job_id in _jobs or any(j.get("profile") == meta["profile"] and j["status"] in report_jobs.ACTIVE
                                           for j in _jobs.values()):
                    raise HTTPException(409, "这个方案已有任务，请先查看进度")
                job = {"operationId": meta["operation"], "id": job_id, "profile": meta["profile"],
                       "status": "queued", "progress": 0, "logs": ["从已校验的完整阶段继续生成"],
                       "outputs": [], "error": None, "createdAt": meta["createdAt"], "finishedAt": None,
                       "configStamp": config_stamp, "_businessRuleScope": scope, "_reportOwner": owner,
                       "_reportSourceScope": meta["scope"], "_resume": journal,
                       "completedStages": list(meta["stages"])}
                _jobs[job_id] = job
                result = report_job_snapshot(job, request)
            submit_report(job_id, target, meta["start"], meta["end"], meta["operation"])
            handoff = True
            return {**result, "stale": False, "staleReason": None}
        except report_resume.Busy:
            raise HTTPException(409, "原任务仍在运行，不需要续接") from None
        except (OSError, sqlite3.Error, ValueError, TypeError, report_resume.ReceiptError):
            raise HTTPException(409, "断点无法核实，请重新开始；旧成品未修改") from None
        finally:
            if not handoff:
                journal.close()

    @app.post("/api/reports/jobs/{job_id}/cancel", response_model=responses.ReportJob)
    def cancel_job(job_id: str, request: Request) -> dict[str, Any]:
        with _jobs_lock:
            job = _jobs.get(job_id)
            owner = job and job.get("_reportOwner")
            if not owner or not owner.matches(request, job_id):
                raise HTTPException(404, "找不到可控制的报告任务")
            profile, scope = job["profile"], job["_reportSourceScope"]

        from terminator.api.profile_sources import verify_saved_source

        target = operations.target_for(PROFILES_DIR, profile)
        source = read_profile(str(target))["data"]
        if report_jobs.source_scope(target, source) != scope:
            raise HTTPException(403, "任务来源或可见范围已变化，不能控制原任务")
        verify_saved_source(source)

        with _jobs_lock:
            if _jobs.get(job_id) is not job:
                raise HTTPException(404, "找不到可控制的报告任务")
            if job["status"] in ("queued", "running") and job.get("_resume"):
                try:
                    job["_resume"].set_status("cancelled")
                except (OSError, report_resume.ReceiptError):
                    raise HTTPException(503, "无法安全标记停止，请重试；原任务未停止") from None
            report_jobs.request_stop(job)
            result = report_job_snapshot(job, request)
            original = dict(job)
        stale, stale_reason = _job_staleness(original)
        return {**result, "stale": stale, "staleReason": stale_reason}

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
        from terminator.business_rule_audit import recorded_usage_for
        from terminator.report_history import list_files, read_manifest

        base = (REPO_ROOT / "outputs").resolve()
        target_dir = (base / name).resolve()
        staging = base / ".report-writing"
        if (base not in target_dir.parents or target_dir == staging or staging in target_dir.parents
                or not target_dir.is_dir()):
            raise HTTPException(404, "产物目录不存在")
        manifest = read_manifest(target_dir) or {}
        return {"name": target_dir.name, "files": list_files(target_dir),
                "businessRuleUsage": recorded_usage_for(target_dir),
                "findingReview": recorded_review(manifest) if not (target_dir / "manifest.json").is_symlink() else None,
                "esOrderEvidence": bool(manifest.get("profile") and manifest.get("engine") == "elasticsearch"
                                        and manifest.get("mock") is False)}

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
        staging = base / ".report-writing"
        if (base not in target_dir.parents or target_dir == staging or staging in target_dir.parents
                or not target_dir.is_dir()):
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
        staging = base / ".report-writing"
        if (base not in target_dir.parents or target_dir == staging or staging in target_dir.parents
                or not target_dir.is_dir()):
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


    app.include_router(settings_routes.router)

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
        if isinstance(spec, (operations.RenameProfile, operations.EditProfileField, operations.MoveLedgerTable, operations.SaveSharedBindings)):
            validate_profile_files(target)
        if _operation_version(target) != spec.revision:
            raise HTTPException(409, "方案或运行配置已变化，请重新读取后再确认")
        with _jobs_lock:
            if any(j["profile"] == spec.profile and j["status"] in report_jobs.ACTIVE
                   for j in _jobs.values()):
                raise HTTPException(409, "当前方案正在生成报告，请先核对任务进度")
        if isinstance(spec, operations.SaveLedgers) and spec.headerReviews:
            verify_header_reviews(target, spec.revision, spec.ledgers, spec.headerReviews)
        if isinstance(spec, operations.ImportRows):
            from terminator.api.header_map import apply
            try:
                data = read_profile(str(target)).get("data") or {}
                headers = list(spec.mapping)
                if spec.uploadToken and file is None:
                    uploads.verify(spec.profile, spec.uploadToken, spec.filename, spec.sha256)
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
                keys = operations.import_identity(data, spec.recreate, spec.appendByContent)
                if spec.mergeFields is not None:
                    keys = data.get("identity_fields") or []
                    if not keys or spec.recreate or spec.appendByContent:
                        raise ValueError("合并更新需行标识，且不能同时追加或替换")
                    if not set(spec.mergeFields) <= set(spec.mapping.values()) - set(keys) - {""}:
                        raise ValueError("更新列必须是已映射的非标识列")
                if set(keys) - set(spec.mapping.values()):
                    raise ValueError("记录标识没有全部映射：" + " + ".join(keys))
            except (ValueError, ProfileError) as exc:
                raise HTTPException(400, str(exc)) from exc
        return target

    @app.post("/api/operations/review-merge", response_model=operations.Review)
    def review_merge(request: str = Form(...), file: UploadFile | None = File(None)):
        try:
            spec = operations.ImportRows.model_validate_json(request)
        except ValueError as exc:
            raise HTTPException(400, "合并更新参数无效") from exc
        if spec.mergeFields is None or bool(spec.uploadToken) == (file is not None):
            raise HTTPException(400, "请核对文件和更新列")
        target = prepare_action(spec, None)
        source = uploads.open(spec.profile, spec.uploadToken, filename=spec.filename, digest=spec.sha256) \
            if spec.uploadToken else nullcontext((file, None))
        with source as (file, checked_digest):
            assert file is not None
            _check_import_file(file)
            if file.filename != spec.filename or (not checked_digest and operations.file_digest(file) != spec.sha256):
                raise HTTPException(400, "请核对文件和更新列")
            stats = import_upload(spec.profile, file, False, json.dumps(spec.mapping), spec.revision,
                                  merge_fields=spec.mergeFields, preview=True)
        impact = operations.impact_of(spec, target)
        current = stats["currentRows"]
        if _operation_version(target) != spec.revision:
            raise HTTPException(409, "方案或数据已变化，请重新核对")
        impact.append(f"预计新增 {stats['added']} 条、更新 {stats['updated']} 条、相同或重复跳过 {stats['skipped']} 条，"
                      f"保留未匹配 {current - stats['matched']} 条，共 {current + stats['added']} 条")
        if "duplicates" in stats:
            impact.insert(-1, f"本批有效行 {stats['total']} 条，同键相同内容重复 {stats['duplicates']} 条")
        return receipts.create(spec, impact, merge_plan=stats.get("_mergePlan"))

    def execute_action(spec: operations.Spec, file: UploadFile | None, op: str, *,
                       expected_plan=None, expected_shared_source=None) -> dict:
        if isinstance(spec, operations.ImportRows):
            checkpoint = (lambda result: receipts.checkpoint_import(op, result)) if spec.appendByContent else None
            if spec.archiveToken:
                try:
                    archive = receipts.archives.get(spec.archiveToken, spec.archive_binding, take=True)
                except ValueError as exc:
                    raise HTTPException(409, str(exc)) from exc
                stats = import_archive_data(PROFILES_DIR / spec.profile, spec.filename, archive,
                                            spec.recreate, spec.mapping, revision=spec.revision,
                                            append_by_content=spec.appendByContent, merge_fields=spec.mergeFields,
                                            expected_plan=expected_plan, append_checkpoint=checkpoint)
            elif file is not None:
                stats = import_upload(spec.profile, file, spec.recreate, json.dumps(spec.mapping), spec.revision,
                                      append_by_content=spec.appendByContent, merge_fields=spec.mergeFields,
                                      expected_plan=expected_plan, append_checkpoint=checkpoint)
            else:
                raise HTTPException(400, "缺少待导入的文件")
            return {k: stats[k] for k in ("total", "success", "failed", "recreated", "index",
                                         "conversionIssues", "fieldsRecognized", "archive", "dataset",
                                         "added", "updated", "skipped", "targetRows") if k in stats}
        if isinstance(spec, operations.RenameProfile):
            result = put_profile_title(spec.profile, {"title": spec.title, "expectedRevision": spec.revision})
            return {"title": result["title"]}
        if isinstance(spec, operations.EditProfileField):
            target = operations.target_for(PROFILES_DIR, spec.profile)
            fields, _ = plan_field_change(target, spec.field, spec.change, spec.value)
            result = save_profile_fields(spec.profile, {"fields": fields, "expectedRevision": spec.revision},
                                         formal=(spec.field, spec.change))
            return {"field": spec.value.strip() if spec.change == "rename" else spec.field,
                    "renamedRefs": result.get("renamedRefs", 0)}
        if isinstance(spec, operations.SaveBody):
            target = operations.target_for(PROFILES_DIR, spec.profile)
            submitted = spec.parts.get("report")
            anchor = spec.savedLayout if submitted is not None else None
            before = read_profile(str(target))["report"] if anchor else None
            saved = put_profile(spec.profile, {**spec.parts, "expectedRevision": spec.revision})
            result = {"written": saved["written"]}
            if anchor and before is not None and submitted is not None:
                try:
                    after = read_profile(str(target))["report"]
                    confirmed = chat_saved_layout.verified_write(spec.profile, anchor, before, submitted, after)
                    if confirmed:
                        result[chat_saved_layout.RESULT_KEY] = confirmed
                except (OSError, ValueError, ProfileError, yaml.YAMLError):
                    logger.warning("verified chat layout receipt unavailable operation=%s", op)
            return result
        if isinstance(spec, operations.MoveLedgerTable):
            from terminator.api.ledger_transfer import plan_ledger_transfer

            target = operations.target_for(PROFILES_DIR, spec.profile)
            try:
                render, change = plan_ledger_transfer(read_profile(str(target)), spec.section, spec.index)

                def check_revision():
                    if _operation_version(target) != spec.revision:
                        raise HTTPException(409, "正式版本已变化，请重新打开台账核对")

                written = profiles_io.write_profile(target, {"render": render}, before_replace=check_revision)
            except (ValueError, ProfileError) as exc:
                raise HTTPException(400, str(exc)) from exc
            except OSError as exc:
                logger.warning("Ledger transfer write failed for %s: %s", spec.profile, type(exc).__name__)
                raise HTTPException(500, "迁移未能保存，原配置保留，请重新核对台账") from exc
            clear_profile_caches(keep_preview_results=True)
            return {"key": change["key"], "sheet": change["sheet"], "written": written}
        if isinstance(spec, operations.SaveSharedBindings):
            from terminator.analysis.shared_thresholds import binding_source
            from terminator.api.shared_binding_edit import proposed_config

            target = operations.target_for(PROFILES_DIR, spec.profile)
            try:
                with _jobs_lock:
                    def checked_revision():
                        validate_profile_files(target)
                        if _operation_version(target) != spec.revision or any(
                            j["profile"] == spec.profile and j["status"] in report_jobs.ACTIVE
                            for j in _jobs.values()
                        ):
                            raise HTTPException(409, "方案、数据或规则已变化，请重新预览绑定")

                    def verify_source(cfg):
                        source = binding_source(cfg)
                        if (source.short if source else None) != expected_shared_source:
                            raise HTTPException(409, "共享规则的数据来源版本已变化，请重新审阅绑定")
                        return source

                    checked_revision()
                    cfg = read_profile(str(target))
                    source = verify_source(cfg)
                    proposed, _, _ = proposed_config(cfg, spec.declaration, spec.replace, source)

                    def before_replace():
                        checked_revision()
                        if source is not None:
                            verify_source(read_profile(str(target)))

                    written = profiles_io.write_shared_rule_metrics(
                        target, proposed["metrics"], before_replace=before_replace,
                    )
            except (ValueError, ProfileError) as exc:
                raise HTTPException(422, str(exc)) from exc
            except OSError as exc:
                logger.warning("Shared binding write failed operation=%s: %s", op, type(exc).__name__)
                raise HTTPException(500, "绑定未保存，请重读方案核对") from exc
            clear_profile_caches(keep_preview_results=True)
            return {"rule": spec.declaration.id, "written": written}
        if isinstance(spec, operations.SaveLedgers):
            report = write_ledgers(spec.profile, {"ledgers": spec.ledgers, "replace": True},
                                   revision=spec.revision, header_proofs=spec.headerReviews)
            return {"count": report["count"]}
        raise HTTPException(400, "不支持此操作")

    def execute_generation(spec, op: str, request: Request, response: Response):
        return schedule_report(ReportRunRequest(profile=spec.profile), request, response, op, spec.revision)

    app.include_router(receipts.router(prepare_action, execute_action, execute_generate=execute_generation))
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

    from terminator.progress import cleanup_observer, job_stop_checkpoint, percent_for, stage_label

    def progress(stage: str, done: int = 0, total: int = 0, message: str = "") -> None:
        label = stage_label(stage)
        with _jobs_lock:
            report_jobs.checkpoint(job)
            if job.get("stage") != stage:
                job["logs"].append(label)
            job.update(stage=stage, stageLabel=label, done=done, total=total, message=message,
                       updatedAt=time.time(), progress=percent_for(stage, done, total))
        logger.info("report job=%s stage=%s %s/%s %s", job_id, stage, done, total, message)

    cleanup_problems = []

    def record_cleanup(resource, category):
        with _jobs_lock:
            cleanup_problems.append(f"{resource} ({category})")

    def check_stop():
        with _jobs_lock:
            report_jobs.checkpoint(job)

    observer = cleanup_observer.set(record_cleanup)
    stop_probe = job_stop_checkpoint.set(check_stop)
    resume = job.get("_resume")
    staging = None
    try:
        started = time.monotonic()
        with _jobs_lock:
            if job["status"] != "queued":
                return
            job.update(status="running", startedAt=time.time())
        try:
            timing_scope = _report_timing_scope(Path(profile_path), start, end, job.get("configStamp"))
        except (OSError, ValueError, RuntimeError):
            timing_scope = None
        progress("profile")
        log("加载 profile")

        from terminator.api.metric_check import run_preflight

        report = run_preflight(profile_path)
        preflight = report["status"]
        for finding in report["findings"]:
            mark = "阻断" if finding["severity"] == "blocking" else "注意"
            log(f"预检[{mark}] {finding['message']}")
            for location in (finding.get("where") or ())[:4]:
                log(f"  引用：{location}")
            if finding.get("fix"):
                log(f"  改法：{finding['fix']}")
        if preflight == "blocked":
            problems = [item["message"] for item in report["findings"] if item["severity"] == "blocking"]
            raise ValueError("配置预检未通过：" + "；".join(problems[:3]))
        if preflight == "passed":
            log("配置预检通过；不等于成品绑定值或业务文字已核对")
        else:
            log("配置预检未完成；若生成成品，不把此状态记作通过")

        from terminator.agent_core import TerminatorAgent
        from terminator.output_naming import build_output_path

        dated_path = build_output_path(str(REPO_ROOT / "outputs"))
        destination = dated_path.with_name(f"{dated_path.name}-{job_id}")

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

        # Keep incomplete files out of history and other jobs' paths. The
        # staging parent shares the destination filesystem for atomic rename.
        with _jobs_lock:
            report_jobs.checkpoint(job)
        staging_root = destination.parent / ".report-writing"
        staging_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if staging_root.is_symlink() or os.path.lexists(destination):
            raise ValueError("该任务的成品目录不可用，未覆盖原成品")
        staging = TemporaryDirectory(prefix="job-", dir=staging_root)
        out = Path(staging.name)
        if resume:
            resume.meta["staging"] = out.name
            try:
                resume.persist()
            except (OSError, report_resume.ReceiptError):
                if resume.meta["stages"]:
                    raise
                resume.open = False
                logger.warning("report job=%s cannot retain recovery metadata; continuing without a checkpoint", job_id)
        business_rule_usage = []
        finding_review = None
        order_capture = None
        if use_mock:
            log("使用方案内置的虚构示例数据" if story else "ES 不可达 → 走 mock 数据（产物结构与真实跑一致，内容为虚构）")
            progress("metrics", message="加载示例数据")
            report_data = _build_mock_report_data(profile_path)
            log(f"渲染 → 输出目录 {destination.name}")
            produced = _render_with_report_data(report_data, out, profile_path, progress)
        else:
            agent = TerminatorAgent()
            agent.confirmed_rule_scope=job.get("_businessRuleScope")
            if cfg:
                from terminator.data import auxiliary_evidence

                selections = (cfg.get("metrics") or {}).get("metrics") or []
                materials = auxiliary_evidence.freeze(Path(profile_path), cfg["data"], selections,
                                                      origin=auxiliary_evidence.connection_stamp(agent.settings))
                confirmed = job.get("configStamp", {}).get("auxiliary_evidence")
                if (confirmed[3] if confirmed else None) != (auxiliary_evidence.stamp(materials) if materials else None):
                    raise ValueError("辅助资料版本与确认时不一致，请重新核对生成")
                agent.confirmed_auxiliary_evidence = materials
            if pinned:
                agent.snapshot = pinned
                agent.aux_snapshot = pinned_aux
                agent.aux_pinned = True
            else:
                from terminator.report_es_archive import Capture

                order_capture = Capture.prepare(Path(profile_path), REPO_ROOT / "data", cfg, start, end)
                agent.archive_order_capture = order_capture
            log(f"分析指标 → 输出目录 {destination.name}")
            produced = agent.generate_report(out, start, end, profile_path, on_progress=progress,
                                             checkpoint_for_render=True, defer_formal_checkpoint=True,
                                             **({"resume": resume} if resume and resume.open else {}),
                                             **({"force_recompute": True} if job.get("_forceRecompute") else {}))
            business_rule_usage = agent.last_rule_usage
            finding_review = agent.last_finding_review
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
            rel = str(p.relative_to(out))
            outputs.append(
                {
                    "name": name,
                    "path": str(p),
                    "size": p.stat().st_size,
                    "rel": rel,
                }
            )
        if not use_mock:
            finding_review = {**(finding_review or {"expected": 0, "missing": []}), "preflight": preflight}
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
        if not outputs:
            raise ValueError("没有完整成品可发布")
        from terminator.report_history import archive_month, write_manifest

        report_month = archive_month((cfg.get("data") or {}).get("target_month")) if not (use_mock or start or end) else ""
        write_manifest(
            out,
            profile=Path(profile_path).name,
            title=_report_display_title(cfg, Path(profile_path).name),
            generated_at=produced_at,
            outputs=produced or {},
            extra={"job_id": job_id, "engine": engine_of(cfg.get("data", {})), "mock": use_mock,
                   **({"timing": timing} if timing else {}),
                   **({"report_month": report_month} if report_month else {}),
                   **({"dataset": pinned.info()} if pinned else {}),
                   **({"finding_review": finding_review} if finding_review else {}),
                   **({"business_rule_usage": business_rule_usage} if not use_mock else {})},
        )
        if not use_mock:
            from terminator.api.profile_sources import verify_saved_source

            current_source = read_profile(profile_path)["data"]
            confirmed_source = job.get("_reportSourceScope")
            if confirmed_source and report_jobs.source_scope(Path(profile_path), current_source) != confirmed_source:
                raise ValueError("生成期间任务来源或可见范围发生变化，未发布报告")
            verify_saved_source(current_source)
            if resume and resume.meta["basis"] is not None:
                target = Path(profile_path)
                implementation = report_resume.implementation()
                version = dataset.current(target, current_source).path.stat()
                if not implementation or operations.digest(
                    [_operation_version(target), implementation, version.st_size, version.st_mtime_ns]
                ) != resume.meta["basis"]:
                    raise ValueError("数据版本或方案在生成中发生变化，未发布报告")
            agent.check_mixed_publication()
        published = {key: destination / Path(path).relative_to(out) for key, path in (produced or {}).items()}
        for item in outputs:
            item["path"] = str(destination / item["rel"])
        with _jobs_lock:
            # Stop and the directory's atomic rename share one decision.
            report_jobs.checkpoint(job)
            if os.path.lexists(destination):
                raise ValueError("该任务的成品目录已存在，未覆盖原成品")
            out.rename(destination)
            job["outputs"] = outputs
            job["mock"] = use_mock
            if finding_review:
                job["findingReview"] = finding_review
            if timing:
                job["timing"] = timing
            job.update(progress=100, stage="done", stageLabel=stage_label("done"), message="", updatedAt=time.time())
            job["finishedAt"] = time.time()
            job["status"] = "done"
        log(f"完成，产物 {len(outputs)} 个")
        if not use_mock:
            try:
                agent.publish_mixed_receipt()
            except Exception:
                logger.warning("report job=%s published but optional statistics receipt could not be retained", job_id)
            try:
                from terminator.report_terminology import save as save_terminology

                save_terminology(Path(profile_path), job_id, destination, agent.last_terminology_review, published)
            except Exception:
                logger.warning("report job=%s published but optional term receipt could not be retained", job_id)
        if order_capture:
            try:
                order_capture.save(job_id, destination, published, produced_at)
            except Exception:
                logger.warning("Historical order evidence could not be retained; report is unchanged")
    except Exception as exc:
        # Keep the job active until the worker has unwound and staging is clean.
        if staging is not None:
            try:
                staging.cleanup()
            except Exception as cleanup:
                record_cleanup("临时出品", type(cleanup).__name__)
                logger.warning("report job=%s stage cleanup failed: %s", job_id, type(cleanup).__name__)
            staging = None
        with _jobs_lock:
            stop_requested = job["status"] == "cancelling"
            if stop_requested and isinstance(exc, PreviewCancelled) and not cleanup_problems:
                report_jobs.stopped(job)
            elif job["status"] != "done":
                error = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
                if cleanup_problems:
                    error = f"{error}；清理尚未完成：" + "、".join(cleanup_problems)
                job.update(status="error", finishedAt=time.time(), error=error)
                job["logs"].append(f"失败: {error}")
        logger.info("report job=%s terminal=%s last_stage=%s", job_id, job["status"], job.get("stage"))
    finally:
        try:
            if staging is not None:
                staging.cleanup()
        finally:
            job_stop_checkpoint.reset(stop_probe)
            cleanup_observer.reset(observer)
            if resume:
                try:
                    resume.set_status("done" if job["status"] == "done" else "cancelled")
                    resume.discard()
                except (OSError, ValueError, report_resume.ReceiptError):
                    resume.close()
                    logger.warning("report job=%s could not clear private recovery receipt", job_id)


app = create_app()
