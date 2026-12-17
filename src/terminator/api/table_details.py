from __future__ import annotations

import json
import secrets
import time
from collections import OrderedDict
from contextlib import closing
from decimal import Decimal
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from fastapi import HTTPException
from pydantic import BaseModel, Field

from terminator.analysis.metrics.standard.aggregate import Module
from terminator.analysis.portable.duckdb import scoped_filters
from terminator.analysis.portable.query import bind
from terminator.config.profile import read_profile
from terminator.config.schema import MetricDefinition
from terminator.data import dataset
from terminator.render.table_rows import filter_rows, order_table_rows
from terminator.render.table_sparklines import sort_sparks, spark_rule


class DetailRequest(BaseModel):
    ticket: str = Field(min_length=1, max_length=80)
    index: int = Field(ge=0, strict=True)
    verifyOnly: bool = Field(default=False, strict=True)
    page: int = Field(default=1, ge=1, le=10000000, strict=True)


@dataclass(frozen=True)
class Selection:
    path: Path
    revision: str
    version: int
    metric: str
    grant: dict
    fields: tuple
    keys: dict
    expires: float


def read_table_policy(path, metric):
    if path.resolve() != path:
        return None
    policy = path.parent.parent / "data" / "table_access.json"
    try:
        grant = json.loads(policy.read_text(encoding="utf8"))[path.name][metric]
        return grant if isinstance(grant, dict) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def permission(path, cfg, metric):
    try:
        grant = read_table_policy(path, metric)
        if grant is None:
            return None
        source = cfg["data"]
        if grant["dataset"] != source["dataset_id"] or not grant["fields"] or not isinstance(grant["fields"], dict):
            return None
        if not all(k in source["field_types"] and isinstance(v, str) and v for k, v in grant["fields"].items()):
            return None
        raw = next(m for m in cfg["metrics"]["metrics"] if m["id"] == metric)
        if raw["module"] != "aggregate" or raw.get("inputs"):
            return None
        params = {k:v for k,v in raw.items() if k in Module.PARAM_KEYS}
        spec = Module().build_analysis(MetricDefinition(metric, "aggregate", params=params))
        if not spec.dimensions or any(d.grain or source["field_types"][d.field] not in ("string", "keyword", "integer") for d in spec.dimensions):
            return None
        if any(m.where for m in spec.measures) or grant["keys"] != {d.key:d.field for d in spec.dimensions}:
            return None
        if any(grant.get(k, []) != obj.get(k, []) for obj, k in [(source,"row_filters"), (raw,"filters")]):
            return None
        if grant.get("period") != raw.get("period") or grant.get("target_month") != source.get("target_month"):
            return None
        return grant, bind(spec, {"data_profile": source})
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return None


class TableDetails:
    def __init__(self, revision):
        self.revision = revision
        self.entries = OrderedDict()
        self.lock = Lock()

    def describe(self, path, cfg, block, result, revision):
        metric = block.get("metric")
        view = block.get("table_view")
        if block.get("rows", "items") != "items" or block.get("nested") or (isinstance(view, dict) and view.get("mode")):
            return None
        access = permission(path, cfg, metric)
        if not access:
            return None
        grant, query = access
        info = dict(fields=grant["fields"], keys=grant["keys"], metric=metric)
        selected = block.get("detail_fields")
        if not isinstance(selected, list) or not selected or not all(isinstance(k, str) and k in grant["fields"] for k in selected):
            return info
        if not result or not revision or result.get("datasetId") != grant["dataset"] or result.get("engine") != "duckdb":
            return info
        if result.get("version") is None or not isinstance(result.get("items"), list):
            return info
        items = result["items"]
        try:
            visible = filter_rows(items, block["row_filter"]) if "row_filter" in block else items
            limit = len(visible) if block.get("limit_unbounded") else int(block.get("limit", 200))
        except (ValueError, TypeError):
            return info
        rules = [spark_rule(c) for c in block.get("columns") or [] if isinstance(c, dict) and not c.get("header_hidden")]
        sort = next((r for r in rules if r and r.get("order") == "latest_desc"), None)
        if limit < 1:
            return info
        ordered = order_table_rows(visible, block) if block.get("table_order") else sort_sparks(visible, sort)
        allowed = {id(r) for r in ordered[:limit]}
        groups = {i:tuple(row[d.key] for d in query.spec.dimensions)
                  for i,row in enumerate(items) if id(row) in allowed}
        ticket = secrets.token_urlsafe(24)
        entry = Selection(path, revision, result["version"], metric, grant,
                          tuple(dict.fromkeys(selected)), groups, time.monotonic()+900)
        with self.lock:
            while self.entries and next(iter(self.entries.values())).expires < time.monotonic():
                self.entries.popitem(last=False)
            self.entries[ticket] = entry
            while len(self.entries) > 128:
                self.entries.popitem(last=False)
        return dict(info, ticket=ticket, selected=list(entry.fields), version=result["version"])

    def fetch(self, req):
        with self.lock:
            entry = self.entries.get(req.ticket)
        if not entry or entry.expires < time.monotonic():
            raise detail_problem(409, "selection_expired", "明细入口已过期，请重新取数")

        def check():
            cfg = read_profile(str(entry.path))
            access = permission(entry.path, cfg, entry.metric)
            if not access or access[0] != entry.grant:
                raise detail_problem(403, "detail_not_allowed", "无权查看明细，请联系方案管理员")
            if req.index not in entry.keys:
                raise detail_problem(403, "row_not_allowed", "当前行不在获准的展示范围内")
            try:
                snap = dataset.current(entry.path, cfg["data"])
            except dataset.DatasetVersionUnavailable:
                raise detail_problem(410, "detail_version_unavailable", "此版明细不可用，请恢复对应的本地数据版本") from None
            try:
                changed = snap.version != entry.version or self.revision(entry.path) != entry.revision
            except dataset.DatasetVersionUnavailable:
                # A linked source can disappear while this row's own snapshot still exists.
                changed = True
            if changed:
                raise detail_problem(409, "detail_version_changed", "方案或数据版本已变化，请重新取数")
            return snap, access[1]

        try:
            snap, query = check()
            if req.verifyOnly:
                return {"version": snap.version}
            result = page_of(snap, query, entry, req)
            check()
            return result
        except HTTPException:
            raise
        except Exception:
            raise detail_problem(503, "temporary_detail_error", "暂时不能读取明细，请稍后重试") from None


def detail_problem(status, code, message):
    return HTTPException(status, {"code": code, "message": message}, headers={"Cache-Control": "no-store"})


def page_of(snap, query, entry, req):
    names = {k:f"c{i}" for i,k in enumerate(snap.schema)}
    if any(snap.schema.get(k) != query.types[k] for k in query.fields.union(entry.fields)):
        raise ValueError("schema")
    filters, params = scoped_filters(query, names)
    for dim, value in zip(query.spec.dimensions, entry.keys[req.index], strict=True):
        filters.append(f"{names[dim.field]} IS NOT DISTINCT FROM ?")
        params.append(value)
    scope = " FROM records WHERE " + " AND ".join(filters)
    select = ", ".join(names[k] for k in entry.fields)
    with closing(dataset.connect(snap.path)) as conn:
        count = conn.execute("SELECT count(*)" + scope, params).fetchone()[0]
        rows = conn.execute("SELECT " + select + scope + " ORDER BY rowid LIMIT 20 OFFSET ?",
                            [*params, (req.page-1)*20]).fetchall()
    return dict(total=count, page=req.page, version=snap.version, columns=[entry.grant["fields"][k] for k in entry.fields],
                rows=[[cell(v) for v in row] for row in rows])


def cell(value):
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return None if value is None else str(value)
