"""Portable, offline profile import. An upload is configuration, never a data backup."""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import shutil
import stat
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, BinaryIO, Literal

import yaml
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from yaml.nodes import MappingNode

from terminator.analysis.metrics._registry import get_metric_modules
from terminator.analysis.portable.runtime import engine_support, local_support
from terminator.api.metric_plan import valid_reference, validate_metric_plan
from terminator.api.profile_plan import NAME_HINT, PROFILE_NAME_RE, known_renderers
from terminator.api.profiles_io import PARTS, write_profile
from terminator.api.report_delivery_routes import _safe_filenames
from terminator.config.profile import metric_requirements_from_profile, read_profile, report_spec_from_profile
from terminator.data import ADAPTERS, dataset
from terminator.logger import get_logger
from terminator.render.number_display import validate_display_config

logger = get_logger()

_REQUIRED = {"data", "metrics", "render", "report"}
_CONFIG = {part + ext: part for part in PARTS for ext in (".yaml", ".yml", ".json")}
_MAX = 16 * 1024 * 1024
_ITEM = 4 * 1024 * 1024
_COUNT = 160
_TEXT_ASSETS = {"prompt_path", "fallback_path", "common_rules_path"}
_LOCAL_ONLY = {"validator", "validator_path", "feedback_path", "source_path"}
_AUTH = {
    "password", "passwd", "username", "api_key", "apikey", "token", "access_token", "refresh_token", "secret",
    "credentials", "authorization", "auth", "client_secret", "private_key", "access_key", "secret_key",
    "es_user", "es_password", "es_url", "es_api_key", "llm_api_key", "llm_token", "llm_base_url", "api_base",
    "es_hosts", "hosts", "endpoint", "urls", "ssl_key", "client_key",
    "base_url",
}
_WIN_DEVICE = re.compile(r"(?i)^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)")
_WIN_BAD = re.compile(r'[:\\?<>"|*\x00-\x1f]')
_ES_INDEX = re.compile(r"[a-z0-9_][a-z0-9_.-]{0,254}")


class BadPackage(ValueError):
    pass


class ProfileImportFinding(BaseModel):
    level: Literal["error", "warning"]
    location: str
    message: str


class ProfileImportCheck(BaseModel):
    name: str
    renamed: bool
    requestedName: str
    digest: str
    title: str
    engine: Literal["duckdb", "elasticsearch"]
    index: str
    period: str
    counts: dict[str, int]
    files: list[str]
    skipped: list[str]
    findings: list[ProfileImportFinding]


class ProfileImportReceipt(BaseModel):
    name: str


@dataclass
class Package:
    check: ProfileImportCheck
    parts: dict
    assets: dict[str, bytes]


def _path(value: str) -> tuple[str, ...]:
    pieces = tuple(value.split("/"))
    if not value or len(value) > 500 or len(pieces) > 12 or any(
        not p or p in (".", "..") or p.endswith((" ", ".")) or len(p) > 160
        or _WIN_DEVICE.match(p) or _WIN_BAD.search(p)
        for p in pieces
    ):
        raise BadPackage("包内包含无效文件路径，请按原方案目录重新打包")
    return pieces


def _add(entries: dict[str, bytes], name: str, content: bytes, seen: set[str]) -> None:
    folded = name.casefold()
    if folded in seen:
        raise BadPackage("包内存在重名文件，请保留一份后重试")
    seen.add(folded)
    entries[name] = content


def _read(file: BinaryIO, limit: int) -> bytes:
    payload = file.read(limit + 1)
    if len(payload) > limit:
        raise BadPackage("方案包超出大小限制（单个文件 4 MB，整个包 16 MB）")
    return payload


def _read_upload(files: list[UploadFile], paths: list[str] | None) -> dict[str, bytes]:
    if not files or len(files) > _COUNT:
        raise BadPackage("请选择一个 ZIP 或最多 160 个文件的方案目录")
    if any((item.size or 0) > _MAX for item in files) or sum(f.size or 0 for f in files) > _MAX:
        raise BadPackage("方案包超出 16 MB")
    entries: dict[str, bytes] = {}
    seen: set[str] = set()
    if paths is None:
        if len(files) != 1 or not (files[0].filename or "").lower().endswith(".zip"):
            raise BadPackage("请选择单个 ZIP 或原方案目录")
        archive = _read(files[0].file, _MAX)
        with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
            members = zipped.infolist()
            if len(members) > _COUNT or sum(p.file_size for p in members) > _MAX:
                raise BadPackage("ZIP 解包后超出限制（最多 160 个条目或 16 MB）")
            for member in members:
                name = member.orig_filename.removesuffix("/") if member.is_dir() else member.orig_filename
                _path(name)
                kind = stat.S_IFMT(member.external_attr >> 16) if member.create_system == 3 else 0
                if kind not in (0, stat.S_IFDIR if member.is_dir() else stat.S_IFREG) or member.flag_bits & 1:
                    raise BadPackage("ZIP 不支持链接、特殊文件或加密条目")
                if member.is_dir():
                    continue
                with zipped.open(member) as handle:
                    _add(entries, name, _read(handle, _ITEM), seen)
    else:
        if len(paths) != len(files):
            raise BadPackage("上传文件与方案目录不匹配")
        for name, item in zip(paths, files):
            _path(name)
            _add(entries, name, _read(item.file, _ITEM), seen)
        if sum(map(len, entries.values())) > _MAX:
            raise BadPackage("方案目录超出 16 MB")
    return entries


class _UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        if isinstance(node, MappingNode):
            keys = [self.construct_object(k, deep=True) for k, _ in node.value]
            if len(keys) != len(set(keys)):
                raise BadPackage("有重复配置键")
        return super().construct_mapping(node, deep=deep)


def _pairs(items):
    result = dict(items)
    if len(items) != len(result):
        raise BadPackage("有重复配置键")
    return result


def _decode(name: str, source: bytes) -> dict:
    try:
        content = source.decode("utf-8-sig")
        if name.endswith(".json"):
            value = json.loads(content, object_pairs_hook=_pairs)
        else:
            nesting = 0
            for event in yaml.parse(content, Loader=yaml.CSafeLoader if hasattr(yaml, "CSafeLoader") else yaml.SafeLoader):
                if isinstance(event, yaml.events.AliasEvent):
                    raise BadPackage("不支持 YAML 别名，请先展开复用配置")
                if isinstance(event, (yaml.events.MappingStartEvent, yaml.events.SequenceStartEvent)):
                    nesting += 1
                    if nesting > 48:
                        raise BadPackage("配置层级过深")
                elif isinstance(event, (yaml.events.MappingEndEvent, yaml.events.SequenceEndEvent)):
                    nesting -= 1
            loader = _UniqueLoader(content)
            try:
                value = loader.get_single_data()
            finally:
                loader.dispose()
        if not isinstance(value, dict):
            raise BadPackage("配置根节点必须是对象")
        return value
    except BadPackage as exc:
        raise BadPackage(f"{name}：{exc}") from None
    except (TypeError, ValueError, yaml.YAMLError, RecursionError):
        raise BadPackage(f"{name}：不是可读的 UTF-8 YAML/JSON 配置") from None


def _visit(value, scope: str, warn, references: dict[str, str], depth: int = 0):
    """Persist plain config only; known machine-local credentials/references never transfer."""
    if depth > 48:
        raise BadPackage("配置层级过深")
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            if not isinstance(key, str):
                raise BadPackage(f"{scope}：配置键必须是文本")
            location = f"{scope}.{key}"
            canonical = key.casefold().replace("-", "_")
            config_slot = scope == "data" or scope == "narrative.llm" or scope.startswith("narrative.")
            if (config_slot and canonical in _AUTH) or canonical in {"authorization", "api_key", "client_secret"}:
                warn(location, "未携带凭据或连接设置")
                continue
            if canonical in _LOCAL_ONLY and (
                scope.startswith("narrative") or re.fullmatch(r"metrics\.metrics\[\d+\]", scope)
            ):
                if child:
                    warn(location, "未携带旧机器上的外部文件或脚本，请在本机重新核对")
                continue
            if child and canonical in {"evidence_source", "history_evidence_source"} and re.fullmatch(r"metrics\.metrics\[\d+\]", scope):
                warn(location, "这份方案不携带原辅助资料；请在当前方案重新登记并绑定留存版本")
            if child and (
                (scope.startswith("narrative") and canonical in _TEXT_ASSETS)
                or (scope == "render.docx" and key == "template")
            ):
                if not isinstance(child, str):
                    raise BadPackage(f"{location}：需要包内的相对文件路径")
                _path(child)
                suffix = PurePosixPath(child).suffix.lower()
                expected = {".docx"} if key == "template" else {".md", ".txt"}
                if suffix not in expected:
                    raise BadPackage(f"{location}：不支持这种资源文件")
                references[child] = location
            result[key] = _visit(child, location, warn, references, depth + 1)
        return result
    if isinstance(value, list):
        return [_visit(x, f"{scope}[{i}]", warn, references, depth + 1) for i, x in enumerate(value)]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if type(value) in (str, bool, int) or value is None or type(value) is float and math.isfinite(value):
        return value
    raise BadPackage(f"{scope}：仅支持文本、数字、开关、对象和数组")


def _suggest(root: Path, requested: str) -> str:
    if not PROFILE_NAME_RE.fullmatch(requested) or _WIN_DEVICE.match(requested):
        raise BadPackage(NAME_HINT)
    for n in range(1, 10_001):
        suffix = f"_{n}" if n > 1 else ""
        candidate = requested[:49 - len(suffix)] + suffix
        if not (root / candidate).exists() and not (root / candidate).is_symlink():
            return candidate
    raise BadPackage("同名方案过多，请输入不同名称")


def _structure(parts: dict, issue) -> dict[str, int]:
    report, render, data = parts["report"], parts["render"], parts["data"]
    layouts = render.get("content_templates") or {}
    if not isinstance(layouts, dict):
        raise BadPackage("render.content_templates：必须是对象")
    metrics = parts["metrics"].get("metrics", [])
    fields = data.get("field_types") or {}
    field_names = (data.get("required_fields") or [])
    if not isinstance(fields, dict) or not isinstance(field_names, list) or not all(isinstance(x, str) for x in field_names):
        raise BadPackage("data：field_types 必须是对象，required_fields 必须是文本数组")
    if not isinstance(metrics, list) or len(metrics) > 1000:
        raise BadPackage("metrics.metrics：必须是最多 1000 项的数组")
    try:
        check = validate_metric_plan(metrics, set(field_names) | set(fields) if field_names or fields else None, fields)
    except (TypeError, ValueError, AttributeError, KeyError):
        raise BadPackage("metrics.metrics：包含当前版本无法读取的指标参数") from None
    for item in check["findings"]:
        level = "warning" if item["kind"] in {"undeclared_param", "unknown_field"} else "error"
        mid = f" [{item['metric']}]" if item.get("metric") else ""
        issue(level, f"metrics{mid}.{item['where']}", item["hint"])
    engine = data.get("engine", "elasticsearch")
    registry = get_metric_modules()
    for i, spec in enumerate(metrics):
        if not isinstance(spec, dict) or not isinstance(spec.get("module"), str):
            continue
        module = spec["module"]
        if module not in registry:
            continue
        try:
            if engine == "duckdb":
                local_support(module, spec.get("inputs"), registry[module])
            elif engine_support(module, registry[module])["elasticsearch"]["state"] == "unavailable":
                raise ValueError("此指标只支持本地 DuckDB")
        except ValueError as exc:
            issue("error", f"metrics.metrics[{i}].module", str(exc))

    chapters = report.get("chapters", [])
    if not isinstance(chapters, list):
        raise BadPackage("report.chapters：必须是数组")
    chapter_ids: set[str] = set()
    section_ids: set[str] = set()
    known = {m.get("id") for m in metrics if isinstance(m, dict) and valid_reference(m.get("id"))}

    def collect(items, scope, seen):
        for i, item in enumerate(items):
            location = f"{scope}[{i}]"
            if not isinstance(item, dict) or not valid_reference(item.get("id")):
                raise BadPackage(f"{location}：缺少有效 id")
            ident = item["id"]
            if ident in seen:
                issue("error", f"{location}.id", "id 重复")
            seen.add(ident)
            yield item, location

    for ch, place in collect(chapters, "report.chapters", chapter_ids):
        sections = ch.get("sections", [])
        if not isinstance(sections, list):
            raise BadPackage(f"{place}.sections：必须是数组")
        if type(ch.get("number", 0)) is not int:
            issue("error", f"{place}.number", "章节序号必须是整数")
        for section, loc in collect(sections, f"{place}.sections", section_ids):
            renderer = section.get("renderer", "placeholder")
            if not isinstance(renderer, str) or renderer not in known_renderers():
                issue("error", f"{loc}.renderer", "当前版本没有此章节渲染器")
            linked = section.get("metrics", [])
            if not isinstance(linked, list) or any(not isinstance(m, str) for m in linked):
                raise BadPackage(f"{loc}.metrics：必须是指标 id 数组")
            for mid in linked:
                if mid not in known:
                    issue("error", f"{loc}.metrics", f"找不到指标 {mid}")

    def check_blocks(blocks, location):
        if not isinstance(blocks, list):
            raise BadPackage(f"{location}：必须是数组")
        for i, item in enumerate(blocks):
            loc = f"{location}[{i}]"
            if not isinstance(item, dict):
                raise BadPackage(f"{loc}：内容块必须是对象")
            mid = item.get("metric")
            if mid is not None and (not isinstance(mid, str) or mid not in known):
                issue("error", f"{loc}.metric", "内容块引用的指标不存在")
            if item.get("type") == "row":
                check_blocks(item.get("blocks") or [], loc + ".blocks")

    templates = layouts.get("sections") or {}
    if not isinstance(templates, dict):
        raise BadPackage("render.content_templates.sections：必须是对象")
    for sid, item in templates.items():
        loc = f"render.content_templates.sections.{sid}"
        if sid not in section_ids:
            issue("warning", loc, "这段排版找不到对应小节")
        if not isinstance(item, dict):
            raise BadPackage(f"{loc}：小节排版必须是对象")
        check_blocks(item.get("blocks") or [], loc + ".blocks")

    outputs = report.get("outputs") or {}
    if not isinstance(outputs, dict):
        raise BadPackage("report.outputs：必须是对象")
    seen_files: set[str] = set()
    occupied_keys = {"ledger"}
    explicit_keys = set()
    for group in outputs.values():
        if isinstance(group, list):
            explicit_keys.update(item["key"] for item in group if isinstance(item, dict)
                                 and isinstance(item.get("key"), str) and item["key"])
    for fmt, items in outputs.items():
        loc = f"report.outputs.{fmt}"
        if fmt not in {"markdown", "html", "docx"}:
            issue("error", loc, "当前版本不识别此输出格式，台账需在 render.ledgers 中配置")
            continue
        if not isinstance(items, list):
            raise BadPackage(f"{loc}：必须是数组")
        suffix = ".md" if fmt == "markdown" else f".{fmt}"
        for i, item in enumerate(items):
            field = f"{loc}[{i}].filename"
            if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
                raise BadPackage(f"{field}：必须是文件名")
            filename = item["filename"]
            if not filename.lower().endswith(suffix):
                issue("error", field, f"文件扩展名应为 {suffix}")
            if filename.casefold() in seen_files:
                issue("error", field, "输出文件名重复")
            seen_files.add(filename.casefold())
            key = item.get("key")
            if key is None or key == "":
                key = f"{fmt}_{i + 1}"
                while key in occupied_keys or key in explicit_keys:
                    key += "_"
                item["key"] = key
                issue("warning", f"{loc}[{i}].key", "已为没有标识的输出分配唯一标识，避免成品下载漏项")
            if not isinstance(key, str) or not key.strip() or key in occupied_keys:
                issue("error", f"{loc}[{i}].key", "输出标识无效或重复，成品下载可能漏项")
            else:
                occupied_keys.add(key)
            if item.get("chapter") is not None and (
                not isinstance(item["chapter"], str) or item["chapter"] not in chapter_ids
            ):
                issue("error", f"{loc}[{i}].chapter", "输出对应的章节不存在")
    ledgers = render.get("ledgers") or {}
    if not isinstance(ledgers, dict):
        raise BadPackage("render.ledgers：必须是对象")
    for key, table in ledgers.items():
        mid = table.get("metric") if isinstance(table, dict) else None
        if not isinstance(mid, str) or mid not in known:
            issue("error", f"render.ledgers.{key}.metric", "台账引用的指标不存在")
    from terminator.render.ledger_compose import validate_compositions
    from terminator.render.ledger_reconciliation import definitions_of
    from terminator.render.xlsx_ledger import configured_route_names

    try:
        validate_compositions(ledgers, configured_route_names(render), definitions_of(parts))
    except (ValueError, TypeError, AttributeError) as exc:
        issue("error", "render.ledgers", str(exc))

    if render.get("ledger_filename"):
        filename = render["ledger_filename"]
        if not isinstance(filename, str) or not filename.lower().endswith(".xlsx"):
            issue("error", "render.ledger_filename", "台账文件扩展名应为 .xlsx")
    if not any(outputs.values()) and not ledgers:
        issue("warning", "report.outputs", "没有配置输出文件，可打开编辑后补充")
    try:
        _safe_filenames(parts)
        for name in seen_files | {str(render.get("ledger_filename") or "分析台账.xlsx")}:
            if len(_path(name)) != 1:
                raise ValueError("输出只能使用单个文件名")
    except (KeyError, TypeError, ValueError):
        issue("error", "report.outputs / render.ledger_filename", "输出文件名或日期变量无效")
    try:
        validate_display_config(render)
    except (ValueError, TypeError) as exc:
        issue("error", "render.number_display", str(exc))
    if not any(error for error in check["findings"] if error["kind"] not in {"undeclared_param", "unknown_field"}):
        try:
            for mid in metric_requirements_from_profile(parts).ids:
                if mid not in known:
                    issue("error", "report / narrative / render", f"找不到指标 {mid}")
            report_spec_from_profile(parts)
        except (ValueError, TypeError, AttributeError, KeyError):
            issue("error", "report / narrative / render", "章节概要、输出或台账结构无法读取，请核对引用")
    return {"metrics": len(metrics), "chapters": len(chapters), "sections": len(section_ids), "ledgers": len(ledgers)}


def _valid_word_template(raw: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as doc:
            members = doc.infolist()
            return ("word/document.xml" in doc.namelist()
                    and len(members) <= 1_000
                    and sum(p.file_size for p in members) <= 32 * 1024 * 1024)
    except zipfile.BadZipFile:
        return False


def _prepare(
    root: Path, files: list[UploadFile], paths: list[str] | None, requested: str, source_index: str = "",
) -> Package:
    entries = _read_upload(files, paths)
    config = [(p, _CONFIG[PurePosixPath(p).name]) for p in entries if PurePosixPath(p).name in _CONFIG
              and len(PurePosixPath(p).parts) <= 2 and not p.startswith(".")]
    parents = {str(PurePosixPath(p).parent) for p, _ in config}
    if len(parents) > 1:
        raise BadPackage("只支持导入一个方案，请选择直接包含配置文件的目录")
    parent = next(iter(parents), ".")
    local_entries = {path if parent == "." else path[len(parent) + 1:]: payload
                     for path, payload in entries.items() if parent == "." or path.startswith(parent + "/")}
    parsed: dict[str, bytes] = {}
    parts: dict = {}
    references: dict[str, str] = {}
    findings: list[ProfileImportFinding] = []

    def issue(level, loc, msg):
        if len(findings) < 80 or level == "error" and not any(x.level == "error" for x in findings):
            findings.append(ProfileImportFinding(level=level, location=loc, message=msg))

    for path, part in sorted(config):
        name = PurePosixPath(path).name
        if part in parts:
            raise BadPackage(f"{part}：存在多个配置版本，请保留一份")
        parsed[path] = entries[path]
        parts[part] = _visit(_decode(name, entries[path]), part, lambda loc, msg: issue("warning", loc, msg), references)
    missing = _REQUIRED - parts.keys()
    if missing:
        raise BadPackage("缺少方案配置：" + "、".join(f"{part}.yaml" for part in sorted(missing)))

    assets: dict[str, bytes] = {}
    for name, loc in references.items():
        if name not in local_entries:
            issue("error", loc, f"包内没有引用的文件：{name}")
            continue
        raw = local_entries[name]
        if PurePosixPath(name).suffix.lower() in {".md", ".txt"}:
            try:
                raw.decode("utf-8")
            except UnicodeError:
                issue("error", loc, "引用的文本不是 UTF-8 编码")
                continue
        elif not _valid_word_template(raw):
            issue("error", loc, "Word 模板无法读取或解包后超出限制")
            continue
        assets[name] = raw
        parsed[name if parent == "." else f"{parent}/{name}"] = raw

    name = _suggest(root, requested)
    data = parts["data"]
    engine = data.get("engine", "elasticsearch")
    if not isinstance(engine, str) or engine not in {"elasticsearch", "duckdb"}:
        raise BadPackage("data.engine：当前版本不识别此计算引擎")
    adapter = data.get("adapter")
    if adapter is not None and (not isinstance(adapter, str) or adapter not in ADAPTERS):
        issue("error", "data.adapter", "当前版本不识别此数据适配器")
    index = data.get("es_index") or ""
    if engine == "duckdb":
        data.pop("es_index", None)
        data.pop("connected_read_only", None)
        data.pop("dataset_id", None)
        issue("warning", "data.dataset_id", "会创建空的本地数据集标识，原数据未导入")
        index = ""
    else:
        if source_index:
            index = source_index
            data["es_index"] = index
        if index and (not isinstance(index, str) or not _ES_INDEX.fullmatch(index)):
            issue("error", "data.es_index", "只支持一个明确的索引名，不支持通配符或远程索引")
            index = ""
        if data.pop("dataset_id", None):
            issue("warning", "data.dataset_id", "已移除旧本地数据集标识")
        if not index:
            issue("error", "data.es_index", "旧方案未指定索引；请输入本机已授权索引名，避免误用本机默认索引")
        issue("warning", "data.es_index", "仅保留索引名，未检查本机授权、范围或取数")
    counts = _structure(parts, issue)
    digest = hashlib.sha256(json.dumps(source_index, ensure_ascii=True).encode())
    for path, raw in sorted(entries.items()):
        digest.update(json.dumps([path, len(raw)], ensure_ascii=True).encode())
        digest.update(raw)
    check = ProfileImportCheck(
        requestedName=requested, renamed=requested != name, name=name, digest=digest.hexdigest(),
        title=str(parts["report"].get("title") or name), engine=engine, index=index,
        period=str(data.get("target_month") or "未设置（按方案范围）"), counts=counts,
        files=list(parsed), skipped=sorted(entries.keys() - parsed.keys()), findings=findings,
    )
    return Package(check, parts, assets)


def _publish(root: Path, package: Package) -> None:
    name = package.check.name
    target = root / name
    if package.check.engine == "duckdb":
        package.parts["data"]["dataset_id"] = dataset.new_id()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".profile-import-", dir=root) as tmp:
        stage = Path(tmp)
        filenames = write_profile(stage, package.parts)
        for name_, payload in package.assets.items():
            path = stage / name_
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        read_profile(str(stage))
        try:
            target.mkdir()
        except FileExistsError as exc:
            raise HTTPException(409, "该名称已被占用，请重新预检") from exc
        try:
            for item in stage.iterdir():
                if item.name != "report.json":
                    item.replace(target / item.name)
            # Listing and loading require the report part: publish it last.
            assert "report.json" in filenames
            (stage / "report.json").replace(target / "report.json")
        except BaseException:
            shutil.rmtree(target)
            raise


def profile_import_router(root: Path) -> APIRouter:
    router = APIRouter(prefix="/api/profile-import")

    def prepare(files, paths, name, source_index):
        try:
            return _prepare(root, files, paths, name.strip(), source_index.strip())
        except BadPackage as exc:
            raise HTTPException(422, str(exc)) from None
        except (zipfile.BadZipFile, zlib.error, NotImplementedError, OSError, RuntimeError, EOFError):
            raise HTTPException(422, "无法读取方案包，请核对文件是否损坏") from None

    @router.post("/check", response_model=ProfileImportCheck)
    def check(files: Annotated[list[UploadFile], File()], name: Annotated[str, Form(max_length=100)],
              paths: Annotated[list[str] | None, Form()] = None,
              source_index: Annotated[str, Form(max_length=255)] = ""):
        package = prepare(files, paths, name, source_index)
        logger.info("方案包预检 配置=%s 跳过=%s", len(package.check.files), len(package.check.skipped))
        return package.check

    @router.post("/commit", response_model=ProfileImportReceipt, status_code=201)
    def commit(
        files: Annotated[list[UploadFile], File()], name: Annotated[str, Form(max_length=100)],
        checked_name: Annotated[str, Form(max_length=49)], digest: Annotated[str, Form(pattern=r"^[a-f0-9]{64}$")],
        reviewed_source: Annotated[bool, Form()],
        paths: Annotated[list[str] | None, Form()] = None,
        source_index: Annotated[str, Form(max_length=255)] = "",
    ):
        package = prepare(files, paths, name, source_index)
        if checked_name != package.check.name or digest != package.check.digest:
            raise HTTPException(409, "文件或可用名称已变更，请重新预检")
        if any(f.level == "error" for f in package.check.findings):
            raise HTTPException(422, "预检仍有问题，请修正后重新导入")
        if not reviewed_source:
            raise HTTPException(422, "请先核对本机数据源和账期")
        try:
            _publish(root, package)
        except (ValueError, TypeError, OSError) as exc:
            logger.warning("方案包写入失败 (%s)", type(exc).__name__)
            raise HTTPException(500, "无法保存方案，未完成导入") from None
        logger.info("方案包导入完成 profile=%s engine=%s，不取数", package.check.name, package.check.engine)
        return ProfileImportReceipt(name=package.check.name)

    return router
