from __future__ import annotations

from contextlib import closing
from decimal import Decimal, localcontext
from typing import Any

from terminator.analysis.portable.definition import bucket_name, offset_minutes
from terminator.analysis.portable.query import MAX_GROUPS, Query, finish
from terminator.data.dataset import Snapshot, connect

_OPERATORS = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}


def _statement(query: Query, snap: Snapshot) -> tuple[str, list]:
    names = {name: f"c{idx}" for idx, name in enumerate(snap.schema)}
    for field in query.fields:
        if snap.schema.get(field) != query.types[field]:
            raise ValueError(f"字段「{field}」与本地数据 v{snap.version} 不符，请核对字段或重新导入")
    select = []
    params = []
    for dimension in query.spec.dimensions:
        expression = names[dimension.field]
        if dimension.grain:
            if query.types[dimension.field] == "datetime":
                expression += f" + INTERVAL ({offset_minutes(query.timezone)}) MINUTE"
            expression = f"date_trunc('{dimension.grain}', {expression})"
        select.append(expression)
    select.append("count(*)")
    for measure in query.spec.measures:
        field = names[measure.field] if measure.field else "*"
        if measure.op == "distinct":
            select.append(f"count(DISTINCT {field})")
        elif measure.op == "count":
            select.append(f"count({field})")
        else:
            select.extend((f"sum({field})", f"count({field})"))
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
    sql = f"SELECT {', '.join(select)} FROM records"
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    if query.spec.dimensions:
        sql += " GROUP BY " + ", ".join(str(i + 1) for i in range(len(query.spec.dimensions)))
    return f"{sql} LIMIT {MAX_GROUPS + 1}", params


def execute(query: Query, metric_id: str, snap: Snapshot) -> dict[str, Any]:
    sql, params = _statement(query, snap)
    with closing(connect(snap.path)) as conn:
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
    result = finish(query, metric_id, rows, total, "duckdb", snap.version)
    result["datasetId"] = snap.dataset
    return result
