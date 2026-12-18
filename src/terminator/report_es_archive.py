"""Default-off, private historical proof for one explicit ES order-rate metric."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from calendar import monthrange
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from terminator.analysis.portable.query import primary_query
from terminator.data.es_client import check_search_result, exact_hit_count
from terminator.report_archive_orders import file_identity


_active_capture = ContextVar("report_es_archive_capture", default=None)


@contextmanager
def capture_scope(capture):
    token = _active_capture.set(capture)
    try:
        yield
    finally:
        _active_capture.reset(token)


def active_capture():
    return _active_capture.get()


POLICY = "es_archived_order_evidence"
HARD_BYTES = 32 * 1024 * 1024
JOB = re.compile(r"[a-f0-9]{12}")
FIELD = r"^[A-Za-z_][A-Za-z0-9_]{0,63}$"


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    access: Literal["trusted-asgi-principal"]
    capture_principals: list[str] = Field(min_length=1, max_length=64)
    read_principals: list[str] = Field(min_length=1, max_length=64)
    index: str = Field(pattern=r"^[a-z0-9_][a-z0-9_.-]{0,254}$")
    metric: str = Field(pattern=FIELD)
    month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    order_field: str = Field(pattern=FIELD)
    date_field: str = Field(pattern=FIELD)
    store_field: str = Field(pattern=FIELD)
    status_field: str = Field(pattern=FIELD)
    flag_field: str = Field(pattern=FIELD)
    cancelled: str = Field(min_length=1, max_length=80)
    complaint: str = Field(min_length=1, max_length=80)
    row_filters: list[dict] = Field(max_length=32)
    retention_hours: int = Field(ge=1, le=2160)
    max_rows: int = Field(ge=1, le=50_000)
    expires_at: str = Field(max_length=48)

    @property
    def fields(self):
        return self.order_field, self.date_field, self.store_field, self.status_field, self.flag_field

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

    @property
    def dates(self):
        first = date.fromisoformat(self.month + "-01")
        return first.isoformat(), first.replace(day=monthrange(first.year, first.month)[1]).isoformat()


def grants_for(profile: Path, data_dir: Path, *, now=None):
    """Administrator grants, never editor or request data."""
    config = data_dir / "table_access.json"
    try:
        if config.resolve() != config or profile.resolve() != profile or not profile.is_dir():
            return ()
        with config.open("rb") as stream:
            raw = stream.read(1_048_577)
        if len(raw) > 1_048_576:
            return ()
        entry = json.loads(raw)[profile.name][POLICY]
        entries = entry.get("grants", [entry])
        if not isinstance(entries, list) or len(entries) > 32:
            return ()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ()
    grants = []
    now = time.time() if now is None else now
    for entry in entries:
        try:
            grant = Grant.model_validate(entry)
            if (len(set(grant.fields)) == 5 and grant.expiry > now
                    and all(_text(identity) for identity in grant.capture_principals + grant.read_principals)):
                grant.dates
                grants.append(grant)
        except (ValueError, TypeError, OverflowError):
            continue
    return tuple(grants)


def config_matches(grant: Grant, profile: dict, index: str):
    from terminator.data.source import engine_of

    d = profile["data"]
    metrics = [m for m in profile["metrics"]["metrics"] if m.get("id") == grant.metric]
    if len(metrics) != 1:
        return False
    m = metrics[0]
    types = d.get("field_types") or {}
    if (engine_of(d) != "elasticsearch" or index != grant.index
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


class Capture:
    def __init__(self, profile, data_dir, grant, principal):
        self.profile = profile
        self.data_dir = data_dir
        self.grant = grant
        self.principal = principal
        self.proof = None
        self.context = None
        self.html_keys = frozenset()

    @classmethod
    def prepare(cls, profile, data_dir, config, index, start, end, principal):
        if not principal:
            return None
        d = config["data"]
        candidates = [grant for grant in grants_for(profile, data_dir)
                      if principal in grant.capture_principals and config_matches(grant, config, index)
                      and (not d.get("target_month") or d["target_month"] == grant.month)
                      and ((start, end) == grant.dates if (start or end) else d.get("target_month") == grant.month)]
        if len(candidates) != 1:
            return None
        grant = candidates[0]
        capture = cls(profile, data_dir, grant, principal)
        try:
            capture.html_keys = visible_html_keys(config, grant.metric)
            if not capture.html_keys:
                return None
            private_directory(data_dir, create=True)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        capture.context = {"data_profile": d, "start_date": start, "end_date": end}
        return capture

    def current(self):
        return any(grant.identity == self.grant.identity and self.principal in grant.capture_principals
                   for grant in grants_for(self.profile, self.data_dir))

    def observe(self, engine, query, metric, result):
        from terminator.analysis.metrics.standalone.scope_metrics import object_conversion
        from terminator.analysis.portable.elasticsearch import _filter

        if metric != self.grant.metric or self.proof is not None:
            return
        g = self.grant
        if not self.current() or engine.index != g.index or engine.concrete_index != g.index or not engine.pit:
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
        deadline = time.monotonic() + 25
        try:
            while count < result["total"]:
                if not self.current() or time.monotonic() >= deadline:
                    return
                body = {
                    "query": _filter(query), "pit": {"id": engine.pit, "keep_alive": "2m"},
                    "size": min(1000, g.max_rows), "timeout": "10s", "track_total_hits": True,
                    "sort": [{"_shard_doc": "asc"}], "_source": {"includes": list(g.fields)},
                }
                if cursor is not None:
                    body["search_after"] = cursor
                page = engine.client.search(body=body, allow_partial_search_results=False)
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
                    order, day, store, status, flag = (raw.get(f) for f in g.fields)
                    if not all(_text(x) for x in (order, day, store, status, flag)):
                        return
                    if date.fromisoformat(day).isoformat() != day or day[:7] != g.month:
                        return
                    candidate = (day, store, status == g.cancelled, flag == g.complaint)
                    measures = hits_by_order.setdefault(order, [0, 0, 0])
                    measures[0] += 1
                    measures[1] += not candidate[2]
                    measures[2] += candidate[3]
                    old = orders.get(order)
                    if old and (old[1] != store or old[2] != candidate[2]):
                        return
                    orders[order] = (min(day, old[0]), store, candidate[2], old[3] or candidate[3]) if old else candidate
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
        if self.current() and (sum(not row[3] for row in rows), sum(row[4] for row in rows)) == (base, complaints):
            self.proof = {"base": base, "complaints": complaints, "rows": rows}

    def save(self, job, out, outputs, produced_at):
        if not self.proof or not self.current() or not JOB.fullmatch(job):
            return
        # Only actual, successfully generated output members are bound. Files
        # outside result folders (including manifests) are not evidence entries.
        files = {}
        for key, path in outputs.items():
            if key not in self.html_keys:
                continue
            item = Path(path)
            if not item.is_relative_to(out) or item.resolve() != item or not item.is_file():
                continue
            rel = item.relative_to(out).as_posix()
            if item.suffix != ".html" or not rel.startswith("html/"):
                continue
            size, digest = file_identity(item)
            if size:
                files[rel] = digest
        if not files or not self.current():
            return
        payload = dict(self.proof, archive=out.name, job=job, profile=self.profile.name,
                       month=self.grant.month, metric=self.grant.metric, policy=self.grant.identity,
                       expires=min(self.grant.expiry, produced_at+self.grant.retention_hours*3600), files=files)
        if payload["expires"] <= time.time():
            return
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        if len(raw) > HARD_BYTES:
            return
        directory = private_directory(self.data_dir, create=True)
        fd, temp = tempfile.mkstemp(dir=directory, prefix=job + ".", suffix=".pending")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if self.current():
                os.replace(temp, directory / (job + ".json"))
        finally:
            Path(temp).unlink(missing_ok=True)


def private_directory(data_dir, *, create=False):
    path = data_dir / "private-es-archive-orders"
    if path.resolve() != path:
        raise OSError("private directory must not be a link")
    # A Windows mode bit is not a Windows ACL. Do not claim privileged
    # retention until this directory can be kept private.
    if os.name != "posix":
        raise OSError("private evidence storage is unavailable on this host")
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    facts = path.stat()
    if facts.st_uid != os.getuid() or facts.st_mode & 0o077 or not path.is_dir():
        raise OSError("private evidence storage is not owner-only")
    return path


def load(data_dir, job):
    if not JOB.fullmatch(job):
        raise ValueError("invalid job identity")
    item = private_directory(data_dir) / (job + ".json")
    if item.resolve() != item or item.stat().st_mode & 0o077 or item.stat().st_uid != os.getuid():
        raise OSError("invalid private evidence file")
    with item.open("rb") as stream:
        raw = stream.read(HARD_BYTES+1)
    if len(raw) > HARD_BYTES:
        raise ValueError("invalid private evidence")
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("job") != job:
        raise ValueError("invalid private evidence")
    return value


def purge_expired(data_dir, *, now=None):
    now = time.time() if now is None else now
    try:
        directory = private_directory(data_dir)
    except OSError:
        return 0
    removed = 0
    for item in directory.iterdir():
        if item.is_symlink() or not item.is_file():
            continue
        if item.suffix == ".pending" and now-item.stat().st_mtime > 3600:
            item.unlink(missing_ok=True)
            continue
        if item.suffix != ".json" or not JOB.fullmatch(item.stem):
            continue
        try:
            value = load(data_dir, item.stem)
            profile = value["profile"]
            if not _text(profile) or Path(profile).name != profile or profile in (".", ".."):
                continue
            if value["expires"] <= now:
                item.unlink(missing_ok=True)
                removed += 1
        except (KeyError, ValueError, TypeError, OSError):
            continue
    return removed
