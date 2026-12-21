from __future__ import annotations

from collections import OrderedDict
from contextlib import closing, nullcontext
from threading import Lock
from decimal import Decimal, localcontext
from typing import Any

from terminator.analysis.portable.definition import bucket_name, offset_minutes
from terminator.analysis.portable.query import MAX_GROUPS, Query, finish
from .statistics import columns, compute, compute_exact, exact_stream, extended
from .query import MAX_COMPOSITE_KEYS
from terminator.data.dataset import Snapshot, append_parent, connect

_OPERATORS = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}


def scoped_filters(query: Query, names: dict[str, str]) -> tuple[list[str], list]:
    params = []
    filters = []
    for pred in query.where:
        field = names[pred.field]
        if pred.op in {"is_null", "not_null"}:
            filters.append(f"{field} IS {'NOT ' if pred.op == 'not_null' else ''}NULL")
        elif pred.op == "in":
            filters.append(f"{field} IN ({','.join('?' for _ in pred.values)})")
        else:
            filters.append(f"{field} {_OPERATORS[pred.op]} ?")
        params.extend(pred.values)
    return filters, params


def _statement(query: Query, schema: dict[str, str], source_name: str, *, offset: int = 0, spill: bool = False) -> tuple[str, list]:
    names = {name: f"c{idx}" for idx, name in enumerate(schema)}
    for field in query.fields:
        if schema.get(field) != query.types[field]:
            raise ValueError(f"字段「{field}」与{source_name}不符，请核对字段或重新导入")
    select = []
    params = []
    for dimension in query.spec.dimensions:
        expression = names[dimension.field]
        if dimension.grain and dimension.grain != "instant":
            if query.types[dimension.field] == "datetime":
                expression += f" + INTERVAL ({offset_minutes(query.timezone)}) MINUTE"
            expression = f"date_trunc('{dimension.grain}', {expression})"
        select.append(expression)
    grouped = extended(query)
    if grouped or spill:
        select.extend(names[name] for name in columns(query))
    select.append("1" if spill else "count(*)")
    for measure in [] if grouped or spill else query.spec.measures:
        field = names[measure.field] if measure.field else "*"
        if measure.op == "distinct":
            select.append(f"count(DISTINCT {field})")
        elif measure.op == "count":
            select.append(f"count({field})")
        else:
            select.extend((f"sum({field})", f"count({field})"))
    filters, bindings = scoped_filters(query, names)
    params.extend(bindings)
    if offset:
        filters.append("rowid >= ?")
        params.append(offset)
    sql = f"SELECT {', '.join(select)} FROM records"
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    if spill:
        return sql, params  # Stream raw typed observations directly into bounded disk storage.
    if grouped:
        return f"{sql} GROUP BY ALL LIMIT {MAX_COMPOSITE_KEYS + 1}", params
    if query.spec.dimensions:
        sql += " GROUP BY " + ", ".join(str(i + 1) for i in range(len(query.spec.dimensions)))
    return f"{sql} LIMIT {MAX_GROUPS + 1}", params


_partials = OrderedDict()
_cache_lock = Lock()


def _merge(before, delta, dimensions):
    groups = {row[:dimensions]: row for row in before}
    with localcontext() as ctx:
        ctx.prec = 50
        for row in delta:
            key = row[:dimensions]
            prev = groups.get(key)
            if prev is None:
                groups[key] = row
                continue
            groups[key] = key + tuple(
                a if b is None else b if a is None else a + b
                for a, b in zip(prev[dimensions:], row[dimensions:], strict=True)
            )
    return list(groups.values())


def _partial_rows(conn, query, snap, source_name):
    sql, params = _statement(query, snap.schema, source_name)
    key = (sql, tuple(params), tuple(snap.schema.items()))
    parent = append_parent(snap)
    with _cache_lock:
        previous = _partials.get((parent, key)) if parent else None
    if previous is not None:
        sql, params = _statement(query, snap.schema, source_name, offset=snap.rows - snap.imported)
    values = conn.execute(sql, params).fetchall()
    if previous is not None:
        values = _merge(previous, values, len(query.spec.dimensions))
    if len(values) <= 2048 and sum(len(str(row)) for row in values) <= 256 * 1024:
        with _cache_lock:
            _partials[snap.path, key] = values
            while len(_partials) > 32:
                _partials.popitem(last=False)
    return values


def execute(query: Query, metric_id: str, snap: Snapshot, *, connection=None) -> dict[str, Any]:
    with (closing(connect(snap.path)) if connection is None else nullcontext(connection)) as conn:
        result = execute_records(query, metric_id, snap.schema, conn, engine="duckdb", version=snap.version,
                                 source_name=f"本地数据 v{snap.version} ", snapshot=snap)
    result["datasetId"] = snap.dataset
    return result


def execute_records(query: Query, metric_id: str, schema: dict[str, str], conn, *, engine: str, version: int | None,
                    source_name: str = "示例数据", snapshot: Snapshot | None = None) -> dict[str, Any]:
    """Execute the same bound query on a caller-owned database containing canonical c0…cN columns."""
    spill = exact_stream(query)
    if extended(query) or spill:
        sql, params = _statement(query, schema, source_name, spill=spill)
        cursor = conn.execute(sql, params)
        def source():
            dimensions = query.spec.dimensions
            while batch := cursor.fetchmany(256 if spill else 4096):
                for parts in batch:
                    group = tuple(bucket_name(v, d.grain) if d.grain and v is not None else v
                                  for v, d in zip(parts, dimensions))
                    yield group, parts[len(dimensions):-1], parts[-1]

        if spill:
            scratch = snapshot.path.parent / "exact-key-scratch" if snapshot is not None else None
            return compute_exact(query, metric_id, source(), engine, version, scratch=scratch)
        return compute(query, metric_id, source(), engine, version)
    if snapshot is not None and all(m.op in {"count", "sum", "avg"} for m in query.spec.measures):
        values = _partial_rows(conn, query, snapshot, source_name)
    else:
        sql, params = _statement(query, schema, source_name)
        values = conn.execute(sql, params).fetchall()
    rows = []
    total = 0
    with localcontext() as ctx:
        ctx.prec = 50
        for parts in values:
            parts = iter(parts)
            row = {}
            for dimension in query.spec.dimensions:
                value = next(parts)
                if value is not None and dimension.grain:
                    value = bucket_name(value, dimension.grain)
                row[dimension.key] = value
            total += next(parts)
            for m in query.spec.measures:
                value = next(parts)
                if m.op in {"sum", "avg"}:
                    count = next(parts)
                    row.setdefault("_samples", {})[m.key] = count
                    if count and m.op == "avg":
                        value = Decimal(value) / count
                row[m.key] = value
            rows.append(row)
    return finish(query, metric_id, rows, total, engine, version)


def _projection_scope(snap, fields, query):
    names = {name: f"c{idx}" for idx, name in enumerate(snap.schema)}
    filters, args = [], []
    if query:
        for name in set(fields) | query.fields:
            if name not in names or snap.schema[name] != query.types.get(name):
                raise ValueError(f"字段「{name}」不符合当前固定的数据版本")
        filters, args = scoped_filters(query, names)
    source = " FROM records" + (" WHERE " + " AND ".join(filters) if filters else "")
    return names, source, args


def projected_batches(snap: Snapshot, fields: list[str], query: Query | None, *, limit: int | None = None):
    names, source, args = _projection_scope(snap, fields, query)
    selection = ", ".join([*(names[k] for k in fields), "rowid"])
    sql = f"SELECT {selection}" + source + " ORDER BY rowid"
    if limit is not None:
        sql += " LIMIT ?"
        args.append(limit)
    with closing(connect(snap.path)) as conn:
        cursor = conn.execute(sql, args)
        while rows := cursor.fetchmany(10000):
            yield rows


def record_pages(query: Query, snap: Snapshot, fields: list[str], *, exact_total=False):
    selected = list(dict.fromkeys(name for name in fields if name in query.types))
    def page(rows):
        return {"hits": {"hits": [
            {"_source": dict(zip(selected, row[:-1], strict=True)), "_source_row": row[-1] + 1} for row in rows
        ]}}

    if not exact_total:
        for rows in projected_batches(snap, selected, query):
            yield page(rows)
        return
    # Both statements are bound to the same immutable dataset version and
    # exact WHERE. COUNT does not materialize or project any raw values.
    names, source, args = _projection_scope(snap, selected, query)
    selection = ", ".join([*(names[k] for k in selected), "rowid"])
    with closing(connect(snap.path)) as conn:
        count = conn.execute("SELECT count(*)" + source, args).fetchone()[0]
        cursor = conn.execute(f"SELECT {selection}" + source + " ORDER BY rowid", args)
        first = page(cursor.fetchmany(10000))
        first["hits"]["total"] = {"value": count, "relation": "eq"}
        yield first
        while rows := cursor.fetchmany(10000):
            yield page(rows)


def legacy_scope_read(scope, snap: Snapshot) -> dict:
    from .legacy_scope import date_aggregation, datum

    names = {name: f"c{i}" for i, name in enumerate(snap.schema)}
    for field in scope.fields:
        if field not in names or snap.schema[field] != scope.query.types.get(field):
            raise ValueError(f"字段「{field}」与固定的本地数据版本不符")
    filters, params = scoped_filters(scope.query, names)
    source = " FROM records" + (" WHERE " + " AND ".join(filters) if filters else "")
    with closing(connect(snap.path)) as conn:
        if not scope.order:
            field = names[scope.projected[0]]
            first, last = conn.execute(f"SELECT min({field}), max({field})" + source, params).fetchone()
            return {"aggregations": {"period_min": date_aggregation(first), "period_max": date_aggregation(last)}}
        key = names[scope.order[-1][0]]
        total, unique = conn.execute(f"SELECT count(*), count(DISTINCT {key})" + source, params).fetchone()
        if unique != total:
            raise ValueError("当前授权范围内末位业务键存在重复或空值，不能按不稳定顺序返回明细")
        projected = ", ".join(names[f] for f in scope.projected)
        ordering = ", ".join(f"{names[f]} {direction.upper()} NULLS LAST" for f, direction in scope.order)
        rows = conn.execute(f"SELECT {projected}" + source + f" ORDER BY {ordering} LIMIT ?",
                            [*params, scope.limit]).fetchall()
    return {"hits": {"total": {"value": total}, "hits": [
        {"_source": {f: datum(value) for f, value in zip(scope.projected, row, strict=True)}} for row in rows
    ]}}
