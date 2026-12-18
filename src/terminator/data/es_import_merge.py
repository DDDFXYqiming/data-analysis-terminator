"""Exact, version-checked ES imports by explicit business identity.

Stage input on disk before writing, so an ambiguous old ID or conflicting input
cannot silently append records. Rebuild and unkeyed ZIP history use the old path.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from elasticsearch import NotFoundError
from elasticsearch.helpers import streaming_bulk
from elasticsearch.serializer import JSONSerializer

from terminator.data.bulk_pipeline import record_bytes
from terminator.logger import get_logger

log = get_logger()
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_INTEGRAL = {"byte", "short", "integer", "long", "unsigned_long"}
_TERMS = 384
_PAGE = 1024


class MergeWriteError(ValueError):
    """Writes may have gone through; only acknowledged changes are counted."""

    def __init__(self, message, *, added, updated, skipped, failed):
        super().__init__(f"合并未完整确认：{message}。已有回执：新增 {added} 条、更新 {updated} 条；请先核对索引，不自动清理")
        self.receipt = {"message": str(self), "added": added, "updated": updated,
                        "skipped": skipped, "failed": failed, "partialWrite": True}


class StaleMergePlan(ValueError):
    """The estimate no longer describes the target; nothing was written."""


def declared_fields(config: dict) -> list[str]:
    fields = config.get("identity_fields", [])
    if (not isinstance(fields, list) or len(fields) > 8
            or any(not isinstance(k, str) or not _FIELD.fullmatch(k) for k in fields)
            or len(fields) != len(set(fields))):
        raise ValueError("记录标识 identity_fields 必须是最多 8 个不重复的精确字段")
    return fields


def _index_uuid(es, index):
    try:
        config = es.indices.get_settings(index=index)
    except NotFoundError:
        return None
    if set(config) != {index}:
        raise ValueError("按记录标识合并须指定唯一具体索引")
    return config[index]["settings"]["index"]["uuid"]


def _specifications(es, index, keys, mapping=None):
    if mapping is None:
        sources = es.indices.get_mapping(index=index)
        if set(sources) != {index}:
            raise ValueError("按记录标识合并须指定唯一具体索引，不能通过别名或索引模式写入")
        mapping = sources[index]
    properties = mapping.get("mappings", {}).get("properties", {})
    result = []
    for name in keys:
        spec = properties.get(name, {})
        kind = spec.get("type")
        cap = spec.get("ignore_above", 8191)
        if (kind not in _INTEGRAL | {"keyword"} or spec.get("index") is False
                or spec.get("doc_values") is False or {"normalizer", "script", "null_value"} & spec.keys()
                or not isinstance(cap, int) or cap < 1):
            raise ValueError(f"记录标识 {name} 需要可精确核对的 Elasticsearch keyword 或整数字段")
        result.append((name, kind, min(cap, 8191)))
    return result


def _value(raw, kind, cap):
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        raise ValueError("记录标识缺失或不是单值")
    shown = str(raw)
    if shown.strip().casefold() in ("", "none", "nan"):
        raise ValueError("记录标识缺失或为空")
    if kind == "keyword":
        if len(shown) > cap:
            raise ValueError("记录标识超过索引支持的长度")
        return shown
    if not re.fullmatch(r"[+-]?\d{1,20}", shown):
        raise ValueError("整型记录标识不是确切整数")
    return int(shown)


def _key(row, specs):
    values = [_value(row.get(name), kind, cap) for name, kind, cap in specs]
    return values[0], json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def _stage(db, records, specs, total, valid_input, selected=()):
    db.execute("""CREATE TABLE staged(
        k TEXT PRIMARY KEY, term TEXT NOT NULL, source BLOB NOT NULL,
        prior TEXT, seq INTEGER, primary_term INTEGER, differs INTEGER
    )""")
    seen = 0
    skipped = 0
    serial = JSONSerializer()
    with db:
        for seen, row in enumerate(records, 1):
            try:
                first, key = _key(row, specs)
            except ValueError as exc:
                raise ValueError(f"第 {seen} 条记录的标识不可用，未写入任何记录：{exc}") from None
            if any(field not in row for field in selected):
                raise ValueError(f"第 {seen} 条缺少选定更新列，本批未写入；空值请保留列并留空")
            # Canonical field order prevents representation-only repeated input.
            source = record_bytes(row, default=serial.default)
            inserted = db.execute("INSERT OR IGNORE INTO staged(k,term,source) VALUES(?,?,?)",
                                  (key,json.dumps(first,ensure_ascii=False),source)).rowcount
            if not inserted:
                previous = db.execute("SELECT source FROM staged WHERE k=?",(key,)).fetchone()[0]
                if previous != source:
                    raise ValueError("本批同一记录标识出现不同内容，未写入任何记录；请核对输入表格")
                skipped += 1
        if seen != total or not valid_input():
            raise ValueError("本批实际行数或类型转换未通过核对；未写入任何记录")
        db.execute("CREATE INDEX staged_terms ON staged(term)")
    return skipped


def _search(es, index, db, specs, visit, *, source_fields=(), exact_total=False):
    """Page a point-in-time view, validating complete ES responses."""
    opened = es.open_point_in_time(index=index, keep_alive="3m")
    pit = opened["id"]
    fields = [s[0] for s in specs]
    try:
        if opened.get("_shards", {}).get("failed"):
            raise ValueError("Elasticsearch 记录标识核对不完整，不能确认写入结果")
        if exact_total:
            count = es.search(pit={"id": pit, "keep_alive": "3m"}, size=0, track_total_hits=True,
                              allow_partial_search_results=False)
            pit = count.get("pit_id", pit)
            total = count["hits"]["total"]
            if count.get("timed_out") or count["_shards"].get("failed") or total["relation"] != "eq":
                raise ValueError("Elasticsearch 总行数核对不完整")
        terms = db.execute("SELECT DISTINCT term FROM staged ORDER BY term")
        while batch := terms.fetchmany(_TERMS):
            values = [json.loads(row[0]) for row in batch]
            after = None
            while True:
                cursor = {"search_after": after} if after is not None else {}
                page = es.search(
                    pit={"id": pit, "keep_alive": "3m"}, query={"terms": {fields[0]: values}},
                    sort=[{"_shard_doc": "asc"}], size=_PAGE, track_total_hits=False,
                    source_includes=[*fields, *source_fields], docvalue_fields=fields, seq_no_primary_term=True,
                    allow_partial_search_results=False, **cursor,
                )
                pit = page.get("pit_id", pit)
                if page.get("timed_out") or page["_shards"].get("failed"):
                    raise ValueError("Elasticsearch 记录标识核对不完整，不能确认写入结果")
                hits = page["hits"]["hits"]
                for hit in hits:
                    found = hit.get("fields", {})
                    if any(len(found.get(field, [])) != 1 for field in fields):
                        raise ValueError("索引里存在缺少标识分量或多值的匹配记录，请先核对")
                    _, key = _key({field: found[field][0] for field in fields}, specs)
                    source = hit.get("_source", {})
                    if not isinstance(source, dict) or _key(source, specs)[1] != key:
                        raise ValueError("索引内记录的标识不能与查询一致核实")
                    visit(key, hit)
                if len(hits) < _PAGE:
                    break
                next_after = hits[-1].get("sort")
                if not next_after or next_after == after:
                    raise ValueError("Elasticsearch 记录标识分页不完整")
                after = next_after
        return total["value"] if exact_total else None
    finally:
        try:
            es.close_point_in_time(id=pit)
        except Exception:
            log.warning("未能主动关闭导入核对视图，将等待过期")


def _update_doc(doc, keys, selected, derived):
    if selected == []:
        return {}
    if selected is not None:
        keep = set(keys) | set(selected)
        doc = {k: v for k, v in doc.items() if k in keep}
    if derived and derived.rules:
        doc = derived.apply(doc, provided_only=True)
    # A numerically equivalent key in old _source must not be rewritten.
    if selected is not None:
        doc = {k: v for k, v in doc.items() if k not in keys}
    return doc


def merge(es, index, records, keys, total, valid_input, *, chunk_size, derived=None,
          selected=None, preview=False, expected_plan=None, create_mapping=None, origin=""):
    planning = preview or expected_plan is not None
    identity = _index_uuid(es, index) if planning else None
    missing = planning and identity is None
    specs = _specifications(es, index, keys, (create_mapping or {}) if missing else None)
    with TemporaryDirectory(prefix="dat_es_merge_") as directory, closing(
        sqlite3.connect(Path(directory)/"input.sqlite")
    ) as db:
        duplicates = _stage(db, records, specs, total, valid_input, selected or ())
        if not preview and not missing:
            refreshed = es.indices.refresh(index=index)
            if refreshed["_shards"]["failed"]:
                raise ValueError("Elasticsearch 刷新后仍无法完整核对，本批未写入")
        serial = JSONSerializer()

        def match(key, hit):
            row = db.execute("SELECT prior,source FROM staged WHERE k=?", (key,)).fetchone()
            if row is None:
                return
            if row[0] is not None:
                raise ValueError("索引中有本批标识对应多条记录，本批未写入；请先核对已有重复，系统不会自动删除")
            differs = None
            if planning:
                patch = _update_doc(json.loads(row[1]), keys, selected, derived)
                current = hit["_source"]
                differs = any(k not in current or record_bytes(current[k]) != record_bytes(v, default=serial.default)
                              for k, v in patch.items())
            db.execute("UPDATE staged SET prior=?,seq=?,primary_term=?,differs=? WHERE k=?",
                       (hit["_id"], hit["_seq_no"], hit["_primary_term"], differs, key))

        # For a preview, only the compared fields and required derived values
        # may be read. The plan locks the actual matched records, not just counts.
        compare = set(selected or ())
        if derived and derived.rules:
            compare.update(derived.types)
        with db:
            current_rows = 0 if missing else _search(
                es, index, db, specs, match, source_fields=sorted(compare - set(keys)),
                exact_total=planning,
            )
        if planning:
            if selected is None:
                raise ValueError("合并预估必须明确选择更新列")
            matched, changed = db.execute(
                "SELECT count(prior), coalesce(sum(differs),0) FROM staged"
            ).fetchone()
            signature = hashlib.sha256(record_bytes([origin, index, identity, current_rows, specs]))
            for row in db.execute("SELECT k,prior,seq,primary_term FROM staged ORDER BY k"):
                signature.update(record_bytes(row) + b"\n")
            stamp = signature.hexdigest()
            if _index_uuid(es, index) != identity:
                raise StaleMergePlan("核对时目标索引已变化，本批未写入，请重新核对")
            if preview:
                return {"total": total, "currentRows": current_rows, "matched": matched,
                        "added": total - duplicates - matched, "updated": changed,
                        "duplicates": duplicates, "skipped": duplicates + matched - changed,
                        "_mergePlan": stamp}
            if stamp != expected_plan:
                raise StaleMergePlan("预检后索引记录已变化，本批未写入，请重新核对")

        def make_doc(key, source, matched):
            doc = json.loads(source)
            if matched:
                changed = _update_doc(doc, keys, selected, derived)
            else:
                changed = derived.apply(doc) if derived and derived.rules else doc
            if _key({**doc, **changed}, specs)[1] != key:
                raise ValueError("派生字段不能改写记录标识，本批未写入任何记录")
            return changed

        if derived and derived.rules or selected is not None:
            with db:
                for rowid, key, source, prior in db.execute("SELECT rowid,k,source,prior FROM staged ORDER BY rowid"):
                    db.execute("UPDATE staged SET source=? WHERE rowid=?",
                               (record_bytes(make_doc(key, source, prior is not None), default=serial.default), rowid))

        writer = es.options(max_retries=0, retry_on_timeout=False)
        if planning and _index_uuid(es, index) != identity:
            raise StaleMergePlan("写入前目标索引已变化，本批未写入，请重新核对")
        if missing:
            # Never modify an index created by someone else after our check.
            writer.indices.create(index=index, mappings=(create_mapping or {}).get("mappings"))
            identity = _index_uuid(es, index)
            if identity is None:
                raise StaleMergePlan("未能核实新索引，本批记录未写入，请重新核对")

        skipped = duplicates
        def actions():
            for key, source, prior, seq, primary in db.execute(
                "SELECT k,source,prior,seq,primary_term FROM staged ORDER BY rowid"
            ):
                doc = json.loads(source)
                if prior is not None:
                    yield {"_op_type":"update","_index":index,"_id":prior,"_if_seq_no":seq,
                           "_if_primary_term":primary,"doc":doc,"detect_noop":True}
                else:
                    identifier = hashlib.sha256(key.encode()).hexdigest()
                    yield {"_op_type":"create","_index":index,"_id":identifier,"_source":doc}

        added = updated = failed = 0
        try:
            for ok, response in streaming_bulk(writer, actions(), chunk_size=chunk_size, max_chunk_bytes=4*1024**2,
                                               raise_on_error=False, max_retries=0):
                op, result = next(iter(response.items()))
                if ok and op == "create" and result.get("result") == "created":
                    added += 1
                elif ok and op == "update" and result.get("result") == "updated":
                    updated += 1
                elif ok and op == "update" and result.get("result") == "noop":
                    skipped += 1
                else:
                    failed += 1
            es.indices.refresh(index=index)
            if failed or added + updated + skipped != total:
                raise ValueError("部分记录未获 Elasticsearch 确认，可能发生并发或写入失败")

            # Verify every touched business key still resolves to the one ID we used.
            db.execute("ALTER TABLE staged ADD COLUMN verified INTEGER NOT NULL DEFAULT 0")
            def verify(key, hit):
                row = db.execute("SELECT prior,verified FROM staged WHERE k=?",(key,)).fetchone()
                if row is None:
                    return
                wanted = row[0] if row[0] is not None else hashlib.sha256(key.encode()).hexdigest()
                if row[1] or hit["_id"] != wanted:
                    raise ValueError("本批标识出现多条或指向其他记录，不能确认索引结果")
                db.execute("UPDATE staged SET verified=1 WHERE k=?",(key,))
            target_rows = _search(es, index, db, specs, verify, exact_total=planning)
            if planning and _index_uuid(es, index) != identity:
                raise ValueError("写后发现同名索引已被更换，无法确认结果归属")
            if db.execute("SELECT 1 FROM staged WHERE verified=0 LIMIT 1").fetchone():
                raise ValueError("本批部分标识写后不可核实")
        except Exception as exc:
            message = str(exc) if type(exc) is ValueError else "连接或保存回执不完整"
            raise MergeWriteError(message, added=added, updated=updated, skipped=skipped, failed=failed) from None
    log.info("ES identity import index=%s added=%d updated=%d skipped=%d",index,added,updated,skipped)
    return {"added": added, "updated": updated, "skipped": skipped,
            **({"targetRows": target_rows} if target_rows is not None else {})}
