from __future__ import annotations

from contextlib import closing
from decimal import Decimal, localcontext
from typing import Any

from terminator.analysis.portable.definition import bucket_name, offset_minutes
from terminator.analysis.portable.query import MAX_GROUPS, Query, finish
from .statistics import columns, compute, extended
from .query import MAX_COMPOSITE_KEYS
from terminator.data.dataset import Snapshot, connect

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


def _statement(query: Query, schema: dict[str, str], source_name: str) -> tuple[str, list]:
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
    if grouped:
        select.extend(names[name] for name in columns(query))
    select.append("count(*)")
    for measure in [] if grouped else query.spec.measures:
        field = names[measure.field] if measure.field else "*"
        if measure.op == "distinct":
            select.append(f"count(DISTINCT {field})")
        elif measure.op == "count":
            select.append(f"count({field})")
        else:
            select.extend((f"sum({field})", f"count({field})"))
    filters, bindings = scoped_filters(query, names)
    params.extend(bindings)
    sql = f"SELECT {', '.join(select)} FROM records"
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    if grouped:
        return f"{sql} GROUP BY ALL LIMIT {MAX_COMPOSITE_KEYS + 1}", params
    if query.spec.dimensions:
        sql += " GROUP BY " + ", ".join(str(i + 1) for i in range(len(query.spec.dimensions)))
    return f"{sql} LIMIT {MAX_GROUPS + 1}", params


def execute(query: Query, metric_id: str, snap: Snapshot) -> dict[str, Any]:
    with closing(connect(snap.path)) as conn:
        result = execute_records(query, metric_id, snap.schema, conn, engine="duckdb", version=snap.version,
                                 source_name=f"本地数据 v{snap.version} ")
    result["datasetId"] = snap.dataset
    return result


def execute_records(query: Query, metric_id: str, schema: dict[str, str], conn, *, engine: str, version: int | None,
                    source_name: str = "示例数据") -> dict[str, Any]:
    """Execute the same bound query on a caller-owned database containing canonical c0…cN columns."""
    sql, params = _statement(query, schema,source_name)
    cursor = conn.execute(sql, params)
    if extended(query):
        def source():
            dimensions = query.spec.dimensions
            while batch := cursor.fetchmany(4096):
                for parts in batch:
                    group = tuple(bucket_name(v, d.grain) if d.grain and v is not None else v
                                  for v, d in zip(parts, dimensions))
                    yield group, parts[len(dimensions):-1], parts[-1]

        return compute(query, metric_id, source(), engine, version)
    values = cursor.fetchall()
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
