from __future__ import annotations

import hashlib
import inspect
import json
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from uuid import uuid4
from pathlib import Path
from typing import Any

from elasticsearch import Elasticsearch
from elasticsearch.helpers import bulk, streaming_bulk

from terminator.data.bulk_pipeline import encoded_rows, parallel_bulk, record_bytes
from terminator.data.adapters import get_data_adapter
from terminator.data.derived_fields import DerivedFields
from terminator.data.excel_loader import ConversionReport
from terminator.data.import_history import ImportHistory
from terminator.data.es_import_merge import declared_fields, merge
from terminator.logger import get_logger

logger = get_logger()

DEFAULT_CHUNK_SIZE = 500


def _append_counts(index, total, success, failed):
    return {"appendCheck": True, "index": index, "total": total, "success": success, "failed": failed,
            "unconfirmed": max(0, total - success - failed)}


class AppendWriteError(ValueError):
    """An explicit content append could not be fully confirmed."""

    def __init__(self, index, total, success, failed, *, uncertain=False):
        stats = _append_counts(index, total, success, failed)
        partial = uncertain or success > 0 or stats["unconfirmed"] > 0
        if partial:
            message = (f"索引 {index} 的整行追加未完整确认：已确认写入 {success} 条、明确拒写 {failed} 条、"
                       f"未获确认 {stats['unconfirmed']} 条（也可能尚未提交）。"
                       "请先核对索引，勿重复提交。")
        else:
            message = f"索引 {index} 整行追加失败：{failed} 条全部被拒写，本批未写入任何记录。请核对字段或索引配置。"
        super().__init__(message)
        self.receipt = {**stats, "partialWrite": partial, "message": message}

_FIELD_TYPE_MAP: dict[str, str] = {
    "empty": "keyword",
    "string": "keyword",
    "datetime": "date",
    "date": "date",
    "number": "double",
    "float": "float",
    "integer": "integer",
    "keyword": "keyword",
    "text": "text",
    "boolean": "boolean",
    "string_list": "keyword",
}


def build_es_mapping(
    field_types: dict[str, Any] | None, keyword_subfields: list[str] | None = None,
) -> dict[str, Any] | None:
    properties: dict[str, dict[str, Any]] = {}
    for name, typ in (field_types or {}).items():
        es_type = _FIELD_TYPE_MAP.get(str(typ).lower(), str(typ).lower())
        prop: dict[str, Any] = {"type": es_type}
        if es_type == "keyword":
            prop["ignore_above"] = 8191
        elif es_type == "date":
            prop["format"] = "yyyy-MM-dd HH:mm:ss||strict_date_optional_time||epoch_millis"
        properties[str(name)] = prop
    if keyword_subfields is not None:
        if not isinstance(keyword_subfields, list):
            raise ValueError("keyword_subfields 必须是字段名列表")
        for name in keyword_subfields:
            if not isinstance(name, str) or properties.get(name, {}).get("type") != "text":
                raise ValueError("keyword_subfields 只能引用已声明的 text 字段")
            properties[name]["fields"] = {"keyword": {"type": "keyword", "ignore_above": 8191}}
    if not properties:
        return None
    return {"mappings": {"properties": properties}}


def import_excel_to_es(
    es: Elasticsearch,
    index: str,
    input_path: Path,
    adapter_id: str | None = None,
    recreate_index: bool = False,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    profile: dict[str, Any] | None = None,
    merge_fields: list[str] | None = None,
    preview: bool = False,
    expected_plan: str | None = None,
    origin: str = "",
) -> dict[str, Any]:
    from terminator.data.es_client import ensure_index

    adapter = get_data_adapter(adapter_id, profile=profile)

    validation = adapter.validate_source(input_path)
    if not validation.ok:
        raise ValueError("文件校验失败：" + "；".join(validation.errors))

    config = profile or {}
    derived = DerivedFields(config)
    fields = {**derived.types, **(config.get("field_types") or {})}
    identity = (config.get("identity_fields", []) if recreate_index else declared_fields(config))
    if not isinstance(identity, list) or any(not isinstance(k, str) or not k.strip() for k in identity):
        raise ValueError("identity_fields 必须是字段名列表")
    if preview or merge_fields is not None:
        if (recreate_index or not identity or merge_fields is None or config.get("row_filters")
                or config.get("connected_read_only") is True
                or len(merge_fields) != len(set(merge_fields))
                or not set(merge_fields) <= set(config.get("field_types", {})) - set(identity) - set(derived.types)):
            raise ValueError("合并更新需要可写入的明确标识与已声明的非标识原始列")
    if config.get("portable"):
        fields = {k: "number" if v == "float" else v for k, v in fields.items()}
    mapping = build_es_mapping(fields, config.get("keyword_subfields"))
    batch = {"updated": 0} if config.get("_archive_batch") and identity and recreate_index else None
    options = {"batch": batch} if batch is not None else {}
    counts = {}

    with _import_slot(index):
        report = ConversionReport()
        kwargs = {"report": report} if "report" in inspect.signature(adapter.load).parameters else {}
        total, records = adapter.load(input_path, **kwargs)
        fast = (config.get("_archive_batch") and not identity and not recreate_index
                and total >= 50000 and chunk_size == DEFAULT_CHUNK_SIZE)
        if fast:
            options["derived"] = derived
            options["parallel"] = True
            chunk_size = 4000
        elif derived.rules and (recreate_index or not identity):
            records = map(derived.apply, records)
        if preview or expected_plan is not None:
            counts = merge(es, index, records, identity, total, lambda: not report.has_issues,
                           chunk_size=chunk_size, derived=derived, selected=merge_fields, preview=preview,
                           expected_plan=expected_plan, create_mapping=mapping, origin=origin)
            if preview:
                return counts
            success, failed = counts["added"] + counts["updated"], 0
        elif recreate_index:
            success, failed = _rebuild(es, index, mapping, records, chunk_size, identity, **options)
        else:
            ensure_index(es, index, mapping=mapping)
            if identity:
                counts = merge(es,index,records,identity,total,lambda:not report.has_issues,
                               chunk_size=chunk_size, derived=derived, selected=merge_fields)
                success, failed = counts["added"] + counts["updated"], 0
            else:
                if config.get("_archive_batch"):
                    history = config.get("_import_history")
                    if isinstance(history, ImportHistory) and history.begin(es, index):
                        options["history"] = history
                checkpoint = config.get("_append_checkpoint")
                if callable(checkpoint):
                    options.update(append_checkpoint=checkpoint, append_total=total)
                success, failed = _bulk_import_chunk(es, index, records, chunk_size, identity, **options)
                try:
                    refreshed = es.indices.refresh(index=index)
                    if callable(checkpoint) and refreshed["_shards"]["failed"]:
                        raise ValueError("索引刷新未全部完成")
                except Exception:
                    if callable(checkpoint):
                        raise AppendWriteError(index, total, success, failed, uncertain=True) from None
                    raise

    issues = report.summary() if report.has_issues else None
    if issues:
        logger.warning("导入有值转不过去：%s", issues["message"])
    return {
        "total": total,
        "success": success,
        "failed": failed,
        "index": index,
        "conversionIssues": issues,
        **(batch if batch and not failed else {}),
        **counts,
    }


_active_imports: set[str] = set()
_import_lock = threading.Lock()


@contextmanager
def _import_slot(index: str) -> Iterator[None]:
    """同进程内拒绝交错写入。多进程部署仍需由调度方按索引串行化。"""
    with _import_lock:
        if index in _active_imports:
            raise ValueError("该索引正在导入，请稍后再试")
        _active_imports.add(index)
    try:
        yield
    finally:
        with _import_lock:
            _active_imports.discard(index)


def _discard_copy(es: Elasticsearch, name: str) -> None:
    try:
        es.indices.delete(index=name)
    except Exception:
        logger.warning("无法清理临时索引 %s，请核查", name, exc_info=True)


def _count(es: Elasticsearch, name: str) -> int:
    refreshed = es.indices.refresh(index=name)
    result = es.count(index=name)
    if refreshed["_shards"]["failed"] or result["_shards"]["failed"]:
        raise ValueError("分片未能全部响应，无法核实记录数")
    return int(result["count"])


def _mappings(es: Elasticsearch, name: str) -> dict[str, Any]:
    result = es.indices.get_mapping(index=name)
    if list(result) != [name]:
        raise ValueError("重建仅支持单个实体索引")
    return result[name]["mappings"]


def _copy_verified(es: Elasticsearch, source: str, dest: str, expected: int) -> None:
    response = es.reindex(
        source={"index": source}, dest={"index": dest, "op_type": "create"}, wait_for_completion=True,
    )
    if (response.get("timed_out") or response.get("failures") or response.get("version_conflicts")
            or response.get("total") != expected or response.get("created") != expected
            or _count(es, dest) != expected or _mappings(es, dest) != _mappings(es, source)):
        raise ValueError(f"复制到 {dest} 后无法确认全部记录与字段映射")


def _rebuild(
    es: Elasticsearch, index: str, mapping: dict[str, Any] | None,
    records: Iterable[dict[str, Any]], chunk_size: int, identity: list[str] | None = None,
    *, batch: dict[str, int] | None = None,
) -> tuple[int, int]:
    run_id = uuid4().hex
    staging = f"{index}__rebuild_{run_id}"
    es.indices.create(index=staging, mappings=(mapping or {}).get("mappings"))
    try:
        options = {"batch": batch} if batch is not None else {}
        success, failed = _bulk_import_chunk(es, staging, records, chunk_size, identity, **options)
        if not success and failed:
            raise ValueError(f"所有 {failed} 条都没能写进索引，已放弃替换，原数据保持不动")
        if not success or failed:
            raise ValueError(f"写入成功 {success} 条，拒写 {failed} 条，已放弃替换，原数据保持不动")
        expected = success - (batch["updated"] if batch else 0)
        if _count(es, staging) != expected:
            raise ValueError("临时索引记录数与写入结果不符，已放弃替换")
        _replace(es, index, staging, expected, f"{index}__previous_{run_id}")
        logger.info("重建完成 %s，已核实 %d 条记录与字段映射", index, expected)
        return success, failed
    finally:
        _discard_copy(es, staging)


def _replace(es: Elasticsearch, index: str, staging: str, rows: int, backup: str) -> None:
    new_mapping = _mappings(es, staging)
    had_old = bool(es.indices.exists(index=index))
    if had_old:
        old_mapping = _mappings(es, index)
        old_count = _count(es, index)
        es.indices.create(index=backup, mappings=old_mapping)
        try:
            _copy_verified(es, index, backup, old_count)
            if _count(es, index) != old_count:
                raise ValueError("备份期间原索引发生变化")
        except Exception:
            _discard_copy(es, backup)
            raise
        # 删除结果不明确时保留完整备份，不能假设原索引已经删除。
        logger.info("已核实 %s 的备份 %s，共 %d 条", index, backup, old_count)
        if not es.indices.delete(index=index).get("acknowledged"):
            raise ValueError(f"无法确认索引替换状态，保留备份 {backup}，请核查")

    created = False
    try:
        es.indices.create(index=index, mappings=new_mapping)
        created = True
        _copy_verified(es, staging, index, rows)
    except Exception as exc:
        # 未确认创建成功时，正式名可能已被另一个写入者使用，不能删除。
        try:
            if created:
                es.indices.delete(index=index)
            if had_old:
                es.indices.create(index=index, mappings=old_mapping)
                _copy_verified(es, backup, index, old_count)
        except Exception as recovery_error:
            logger.exception("恢复 %s 未完成，需人工核查", index)
            note = f"，保留备份 {backup}" if had_old else ""
            raise ValueError(f"替换失败且无法确认恢复结果{note}，请核查后再操作") from recovery_error
        if had_old:
            _discard_copy(es, backup)
            raise ValueError("替换失败，已恢复原索引并核对记录与映射") from exc
        raise
    if had_old:
        _discard_copy(es, backup)


def _has_identity(record: dict[str, Any], identity: list[str] | None) -> bool:
    return bool(identity) and all(
        record.get(k) is not None and str(record[k]).strip().lower() not in ("", "nan", "none") for k in identity
    )


def _build_doc_id(record: dict[str, Any], identity: list[str] | None = None) -> str:
    if identity and _has_identity(record, identity):
        values = [record.get(key) for key in identity]
        key = json.dumps(values, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
        return hashlib.sha256(key.encode("utf-8")).hexdigest()

    return hashlib.md5(record_bytes(record, default=str)).hexdigest()


def _bulk_import_chunk(
    es: Elasticsearch,
    index: str,
    records: Iterable[dict[str, Any]],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    identity: list[str] | None = None,
    *, batch: dict[str, int] | None = None, parallel: bool = False, history: ImportHistory | None = None,
    derived: DerivedFields | None = None,
    append_checkpoint=None, append_total=None,
) -> tuple[int, int]:
    parallel = parallel and not identity
    total_success = 0
    total_failed = 0

    def gen_actions():
        seen: dict[bytes, int] = {}
        if history is not None:
            for pos in range(0, len(history.ids), 16):
                key = bytes(history.ids[pos:pos + 16])
                seen[key] = seen.get(key, 0) + 1
        stream = encoded_rows(records, derived) if parallel else records
        for record in stream:
            if parallel:
                key, source = record
                base = key.hex()
            else:
                source = record
                base = _build_doc_id(record, identity)
                key = bytes.fromhex(base)
            if history is not None and len(key) == 16:
                history.ids.extend(key)
            occurrence = seen.get(key, 0)
            seen[key] = occurrence + 1
            if occurrence and batch is not None and _has_identity(record, identity):
                batch["updated"] += 1
                occurrence = 0
            yield {
                "_index": index,
                "_id": base if occurrence == 0 else f"{base}#dup{occurrence}",
                "_source": source,
            }

    # Only the explicitly confirmed content-append flow uses this durable
    # receipt. Save the initial state before passing any actions to ES.
    tracked = append_checkpoint is not None
    if tracked:
        append_checkpoint(_append_counts(index, append_total, 0, 0))
    last_saved = 0
    try:
        writer = es.options(max_retries=0, retry_on_timeout=False) if tracked else es
        if parallel or tracked:
            if parallel:
                replies = parallel_bulk(
                    writer, gen_actions(), chunk_size=chunk_size, thread_count=4 if derived else 2, queue_size=4 if derived else 2,
                    max_chunk_bytes=4 * 1024**2,
                )
            else:
                replies = streaming_bulk(writer, gen_actions(), chunk_size=chunk_size,
                                         raise_on_error=False, max_retries=0)
            errors = []
            for ok, item in replies:
                if ok:
                    total_success += 1
                else:
                    total_failed += 1
                    if len(errors) < 5:
                        errors.append(item)
                observed = total_success + total_failed
                if tracked and observed - last_saved >= min(chunk_size, 500):
                    append_checkpoint(_append_counts(index, append_total, total_success, total_failed))
                    last_saved = observed
        else:
            total_success, errors = bulk(es, gen_actions(), chunk_size=chunk_size, raise_on_error=False)
            total_failed = len(errors) if isinstance(errors, list) else 0
        for err in errors[:5] if total_failed else ():
            item = err.get("index", {})
            error = item.get("error")
            logger.warning("写入被拒，状态 %s，类型 %s", item.get("status"),
                           error.get("type") if isinstance(error, dict) else None)
        if tracked:
            append_checkpoint(_append_counts(index, append_total, total_success, total_failed))
    except Exception as exc:
        if tracked:
            logger.warning("追加批次回执不完整 type=%s accepted=%d rejected=%d",
                           type(exc).__name__, total_success, total_failed)
            raise AppendWriteError(index, append_total, total_success, total_failed, uncertain=True) from None
        logger.error(f"Bulk import failed: {exc}")
        raise
    if tracked and (total_failed or total_success != append_total):
        raise AppendWriteError(index, append_total, total_success, total_failed)

    logger.info(f"Import complete: {total_success} success, {total_failed} failed")
    return total_success, total_failed

