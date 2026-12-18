"""Bounded, private order evidence from the same ES PIT used by a formal report."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from terminator.analysis.portable.query import primary_query
from terminator.data.es_client import check_search_result, exact_hit_count
from terminator.report_archive_orders import file_identity

POLICY = "es_archived_order_evidence"
MAX_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
JOB = re.compile(r"[a-f0-9]{12}")
FIELD = r"^[A-Za-z_][A-Za-z0-9_]{0,63}$"
class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    index: str = Field(pattern=r"^[a-z0-9_][a-z0-9_.-]{0,254}$")
    metric: str = Field(pattern=FIELD)
    month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    order_field: str = Field(pattern=FIELD)
    date_field: str = Field(pattern=FIELD)
    index_uuid: str = Field(pattern=r"^[a-zA-Z0-9_-]{22}$")
    store_field: str | None = Field(default=None, pattern=FIELD)
    status_field: str = Field(pattern=FIELD)
    flag_field: str = Field(pattern=FIELD)
    cancelled: str = Field(min_length=1, max_length=80)
    complaint: str = Field(min_length=1, max_length=80)
    row_filters: list[dict] = Field(max_length=32)
    retention_hours: int = Field(ge=1, le=720)
    max_rows: int = Field(ge=1, le=20_000)
    expires_at: str = Field(max_length=48)

    @property
    def fields(self):
        return tuple(field for field in (self.order_field, self.date_field, self.store_field, self.status_field, self.flag_field) if field)

    @property
    def expiry(self):
        stamp = datetime.fromisoformat(self.expires_at)
        if stamp.utcoffset() is None:
            raise ValueError("expiry must specify a timezone")
        return stamp.timestamp()

    @property
    def identity(self):
        return hashlib.sha256(json.dumps(self.model_dump(), sort_keys=True, ensure_ascii=False,
                                         separators=(",", ":")).encode()).hexdigest()

def config_matches(grant: Grant, profile: dict, index: str):
    from terminator.data.source import engine_of

    d = profile["data"]
    metrics = [m for m in profile["metrics"]["metrics"] if m.get("id") == grant.metric]
    if len(metrics) != 1:
        return False
    m = metrics[0]
    types = d.get("field_types") or {}
    if (engine_of(d) != "elasticsearch" or index != grant.index
            or d.get("connected_read_only") is True or d.get("history_origin")
            or not d.get("es_index")
            or (d.get("timezone") or "UTC") != "UTC" or d.get("date_field") != grant.date_field
            or types.get(grant.date_field) != "date"
            or any(types.get(k) not in ("keyword", "string") for k in grant.fields if k != grant.date_field)
            or d.get("row_filters", []) != grant.row_filters
            or m.get("module") != "object_conversion" or any(m.get(k) for k in ("scope", "inputs", "filters", "period"))
            or m.get("conversion_group_field")):
        return False
    return all(m.get(key) == want for key, want in {
        "conversion_object_field": grant.order_field,
        "conversion_month_field": grant.date_field,
        "base_field": grant.status_field, "base_op": "ne", "base_value": grant.cancelled,
        "conversion_field": grant.flag_field, "conversion_op": "eq", "conversion_value": grant.complaint,
    }.items())


def visible_html_keys(profile: dict, metric: str) -> frozenset[str]:
    """Only a rendered rate or its known equivalent formula binds a document."""
    from terminator.config.profile import report_spec_from_profile

    spec = report_spec_from_profile(profile)
    formulas = {
        m["id"] for m in profile["metrics"]["metrics"]
        if m.get("module") == "metric_formula" and m.get("formula_percent") is True
        and m.get("formula_expression") == "complaints / valid"
        and m.get("formula_bindings") == ["complaints=convertedObjects", "valid=baseObjects"]
        and m.get("inputs") == {"complaints": metric, "valid": metric}
    }
    templates = (profile["render"].get("content_templates") or {}).get("sections") or {}
    chapters = set()
    for chapter in spec.chapters:
        for section in chapter.sections:
            if section.renderer != "table_section":
                continue
            for block in templates.get(section.id, {}).get("blocks", []):
                call, text = block.get("metric"), block.get("text")
                if type(text) is not str or block.get("type") != "template" or call not in section.metrics:
                    continue
                if (call == metric and any(x in text for x in ("{rate:pct}", "{rate}%"))) or (
                    call in formulas and "{shown}" in text
                ):
                    chapters.add(chapter.id)
    return frozenset(out.key for out in spec.html_outputs
                     if chapters and (not out.chapter_id or out.chapter_id in chapters))


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 128 and not any(ord(c) < 32 for c in value)


def grants_for(profile):
    """Same trusted deployment-admin boundary as existing row details."""
    from terminator.api.table_details import read_table_policy

    policy = read_table_policy(profile, POLICY)
    if not policy:
        return ()
    rows = policy.get("grants") if set(policy) == {"grants"} else [policy]
    if not isinstance(rows, list) or len(rows) > 32:
        return ()
    result = []
    for entry in rows:
        try:
            grant = Grant.model_validate(entry)
            if len(set(grant.fields)) == len(grant.fields):
                date.fromisoformat(grant.month + "-01")
                grant.expiry
                result.append(grant)
        except (ValueError, TypeError, OverflowError):
            continue
    return tuple(result)


class Capture:
    def __init__(self, target, store, grant, config, html_keys):
        self.target = target
        self.store = store
        self.grant = grant
        self.proof = None
        self.context = {"data_profile": config["data"]}
        self.html_keys = html_keys

    @classmethod
    def prepare(cls, target, store, config, start, end):
        if start or end:
            return None
        data = config.get("data") or {}
        try:
            candidates = [g for g in grants_for(target) if g.expiry > time.time()
                          and g.month == data.get("target_month")
                          and config_matches(g, config, data.get("es_index"))]
            if len(candidates) == 1 and (keys := visible_html_keys(config, candidates[0].metric)):
                return cls(target, store, candidates[0], config, keys)
        except (OSError, TypeError, ValueError, KeyError):
            pass
        return None

    def current(self):
        return sum(g.identity == self.grant.identity and g.expiry > time.time()
                   for g in grants_for(self.target)) == 1

    def accepts(self, engine):
        g = self.grant
        try:
            props = engine.client.options(request_timeout=2, max_retries=0).indices.get_settings(
                index=g.index, name="index.uuid", expand_wildcards="none")
            return (self.current() and set(props) == {g.index}
                    and props[g.index]["settings"]["index"]["uuid"] == g.index_uuid)
        except Exception:
            return False

    def observe(self, engine, query, metric, result, index_verified):
        from terminator.analysis.metrics.standalone.scope_metrics import object_conversion
        from terminator.analysis.portable.elasticsearch import _filter

        if metric != self.grant.metric or self.proof is not None:
            return
        g = self.grant
        if not index_verified or engine.index != g.index or not engine.pit or not self.accepts(engine):
            return
        intended = primary_query(self.context)
        if (query.where != intended.where or query.timezone != intended.timezone
                or [(d.key, d.field, d.grain) for d in query.spec.dimensions]
                != [("object_key", g.order_field, None), ("group", g.date_field, "month")]):
            return
        measures = {m.key: (m.op, [(c.field, c.op, c.value) for c in (m.where or ())]) for m in query.spec.measures}
        if measures != {"records": ("count", []), "base_hits": ("count", [(g.status_field, "ne", g.cancelled)]),
                        "conversion_hits": ("count", [(g.flag_field, "eq", g.complaint)])}:
            return
        if (not result.get("complete") or type(result.get("total")) is not int
                or not 0 <= result["total"] <= g.max_rows):
            return
        # A transformed, nested or non-scalar field cannot be treated as an
        # exact projection of the report's original order.
        for name in g.fields:
            mapping = engine.fields.get(name, {})
            allowed = {"date"} if name == g.date_field else {"keyword"}
            if mapping.get("type") not in allowed or any(k in mapping for k in ("script", "normalizer", "null_value")):
                return
        formal = object_conversion(result, True, monthly=True)
        if formal.get("status") != "ok" or formal.get("excluded"):
            return
        base, complaints = formal["baseObjects"], formal["convertedObjects"]
        if not base or any(p.get("group") not in (g.month,) for p in formal["groupRows"]):
            return
        orders = {}
        hits_by_order = {}
        cursor = None
        count = 0
        deadline = time.monotonic() + 12
        try:
            while count < result["total"]:
                if not self.current() or time.monotonic() >= deadline:
                    return
                body = {
                    "query": _filter(query), "pit": {"id": engine.pit, "keep_alive": "2m"},
                    "size": min(500, g.max_rows), "timeout": "4s", "track_total_hits": True,
                    "sort": [{"_shard_doc": "asc"}], "_source": {"includes": list(g.fields)},
                }
                if cursor is not None:
                    body["search_after"] = cursor
                page = engine.client.options(request_timeout=5, max_retries=0).search(
                    body=body, allow_partial_search_results=False)
                engine.pit = page.get("pit_id") or engine.pit
                check_search_result(page)
                shards = page.get("_shards", {})
                if (page.get("terminated_early") or shards.get("successful") != shards.get("total")
                        or type(shards.get("total")) is not int or exact_hit_count(page["hits"]) != result["total"]):
                    return
                hits = page["hits"]["hits"]
                if not hits:
                    return
                cursor_after = hits[-1].get("sort")
                if not cursor_after or cursor_after == cursor:
                    return
                cursor = cursor_after
                count += len(hits)
                if count > result["total"]:
                    return
                for hit in hits:
                    raw = hit["_source"]
                    order, day, status, flag = (raw.get(f) for f in (g.order_field, g.date_field, g.status_field, g.flag_field))
                    store = raw.get(g.store_field) if g.store_field else ""
                    if not all(_text(x) for x in (order, day, status, flag)) or g.store_field and not _text(store):
                        return
                    if date.fromisoformat(day).isoformat() != day or day[:7] != g.month:
                        return
                    candidate = (day, store, status == g.cancelled, flag == g.complaint)
                    measures = hits_by_order.setdefault(order, [0, 0, 0])
                    measures[0] += 1
                    measures[1] += not candidate[2]
                    measures[2] += candidate[3]
                    old = orders.get(order)
                    if old and old[:3] != candidate[:3]:
                        return
                    orders[order] = (day, store, candidate[2], old[3] or candidate[3]) if old else candidate
        except Exception:
            # The report remains valid after its metric succeeded; incomplete
            # capture must not emit any row, exception body or partial proof.
            return
        actual = {item["object_key"]: [item[k] for k in ("records", "base_hits", "conversion_hits")]
                  for item in result["items"] if item["group"] == g.month}
        if hits_by_order != actual:
            return
        # Only the stable keys, day, and two booleans are retained, not the raw
        # status and flag texts, nor arbitrary source fields.
        rows = [(k, a, b, c, d and not c) for k, (a, b, c, d) in sorted(orders.items())]
        if time.monotonic() <= deadline and self.current() and (sum(not row[3] for row in rows), sum(row[4] for row in rows)) == (base, complaints):
            self.proof = {"base": base, "complaints": complaints, "rows": rows}

    def save(self, job, out, outputs, produced_at):
        from terminator.config.profile import read_profile

        if not self.proof or not self.current() or not JOB.fullmatch(job):
            return
        cfg = read_profile(str(self.target))
        if not config_matches(self.grant, cfg, cfg["data"].get("es_index")):
            return
        files = {}
        for key, path in outputs.items():
            item = Path(path)
            if (key not in self.html_keys or not item.is_relative_to(out) or item.resolve() != item
                    or not item.is_file() or not item.relative_to(out).as_posix().startswith("html/")):
                continue
            size, digest = file_identity(item)
            if size:
                files[item.relative_to(out).as_posix()] = digest
        if not files or not self.current():
            return
        grant = self.grant
        expires = min(grant.expiry, produced_at + grant.retention_hours * 3600)
        if expires <= time.time():
            return
        rows = json.dumps(self.proof["rows"], ensure_ascii=False, separators=(",", ":"))
        if len(rows.encode()) > MAX_BYTES:
            return
        metadata = json.dumps(dict(profile=self.target.name, archive=out.name, month=grant.month, policy=grant.identity,
                                   metric=grant.metric, files=files, expires=expires,
                                   base=self.proof["base"], complaints=self.proof["complaints"],
                                   rows_sha256=hashlib.sha256(rows.encode()).hexdigest()))
        with closing(open_store(self.store, create=True)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prune(db)
            used, count = db.execute("SELECT coalesce(sum(bytes),0),count(*) FROM receipts").fetchone()
            if count >= 4096 or used + len(rows.encode()) > MAX_TOTAL_BYTES or not self.current():
                return
            db.execute("INSERT INTO receipts VALUES (?,?,?,?,?)", (job, expires, metadata, rows, len(rows.encode())))


def open_store(data, *, create=False):
    private = data / "private-es-order-evidence"
    file = private / "receipts.sqlite3"
    if create:
        private.mkdir(mode=0o700, exist_ok=True)
    if private.resolve() != private or file.resolve() != file:
        raise OSError("订单留存不能写入重定向位置")
    if os.name == "posix":
        st = private.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise OSError("留存目录不是仅服务账户可访问")
    if not file.is_file() and not create:
        raise FileNotFoundError(file)
    db = sqlite3.connect(file, timeout=2)
    if create:
        if os.name == "posix":
            file.chmod(0o600)
        db.execute("""CREATE TABLE IF NOT EXISTS receipts(
                   job TEXT PRIMARY KEY, expires REAL NOT NULL, meta TEXT NOT NULL, rows TEXT, bytes INTEGER NOT NULL)""")
    db.execute("PRAGMA secure_delete=ON")
    return db


def prune(db, *, now=None):
    now = time.time() if now is None else now
    db.execute("UPDATE receipts SET rows=NULL,bytes=0 WHERE rows IS NOT NULL AND expires<=?", (now,))
    db.execute("DELETE FROM receipts WHERE expires<=?", (now-90*86400,))


def sweep(data):
    try:
        with closing(open_store(data)) as db, db:
            prune(db)
    except (OSError, sqlite3.Error):
        pass
