from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext, ROUND_HALF_UP
from typing import Any

from terminator.analysis.portable.definition import INTEGER_OPS, AnalysisSpec, Condition, Measure, literal, offset_minutes

MAX_GROUPS = 100_000
MAX_COMPOSITE_KEYS = 1_000_000


@dataclass(frozen=True)
class Predicate:
    field: str
    op: str
    values: tuple[Any, ...]


@dataclass(frozen=True)
class Query:
    spec: AnalysisSpec
    types: dict[str, str]
    where: tuple[Predicate, ...]
    timezone: str
    preserve_measure_values: bool = False

    @property
    def fields(self) -> set[str]:
        return self.spec.fields() | {p.field for p in self.where}


def bind(spec: AnalysisSpec, context: dict[str, Any], *, preserve_measure_values=False, all_periods=False) -> Query:
    data = context["data_profile"]
    types = data.get("field_types") or {}
    spec.check_fields(types)
    timezone = spec.timezone or data.get("timezone") or "UTC"
    offset_minutes(timezone)
    allowed = [Condition.model_validate(value) for value in data.get("row_filters", [])]
    if allowed:
        spec.model_copy(update={"filters": allowed}).check_fields(types)
    conditions = [*allowed, *spec.filters]
    if spec.period:
        if spec.period.start and spec.period.end:
            kind = types[spec.period.field]
            if literal(spec.period.start, kind, timezone) >= literal(spec.period.end, kind, timezone):
                raise ValueError("起始时间须早于结束时间，结束时间不计入")
        if spec.period.start:
            conditions.append(Condition(field=spec.period.field, op="gte", value=spec.period.start))
        if spec.period.end:
            conditions.append(Condition(field=spec.period.field, op="lt", value=spec.period.end))
    if not all_periods and (context.get("start_date") or context.get("end_date")):
        field = data.get("date_field") or "timestamp"
        if types.get(field) not in {"date", "datetime"}:
            raise ValueError("方案未指定有效的日期字段，不能应用运行区间")
        if context.get("start_date"):
            conditions.append(Condition(field=field, op="gte", value=context["start_date"]))
        if context.get("end_date"):
            end = date.fromisoformat(context["end_date"][:10]) + timedelta(days=1)
            conditions.append(Condition(field=field, op="lt", value=end.isoformat()))
    month = str(data.get("target_month") or "").strip()
    if month and not all_periods:
        field = data.get("month_field") or "data_month"
        conditions.append(Condition(field=field, op="eq", value=int(month) if types.get(field) == "integer" else month))
    from terminator.data.query_scope import query_context

    if context.get("query") is not None:
        expected = query_context(context.get("start_date"), context.get("end_date"), data, "")["query"]
        if context["query"] != expected:
            raise ValueError("通用分析不支持附加 ES DSL，请使用方案的行级筛选")
    predicates = []
    for item in conditions:
        if item.field not in types:
            raise ValueError(f"筛选字段「{item.field}」没有声明类型")
        raw = item.value if isinstance(item.value, list) else ([] if item.value is None else [item.value])
        predicates.append(Predicate(item.field, item.op, tuple(literal(v, types[item.field], timezone) for v in raw)))
    return Query(spec, types, tuple(predicates), timezone, preserve_measure_values)


def primary_query(context: dict[str, Any], *, all_periods: bool = False) -> Query:
    spec = AnalysisSpec(measures=[Measure(key="records", op="count")])
    return bind(spec, context, all_periods=all_periods)


def finish(
    query: Query,
    metric_id: str,
    rows: list[dict[str, Any]],
    total: int,
    engine: str,
    version: int | None = None,
) -> dict[str, Any]:
    spec = query.spec
    if len(rows) > MAX_GROUPS:
        raise ValueError(f"分组超过 {MAX_GROUPS} 组，请缩小范围")
    sorts = [(s.key, s.order == "desc") for s in spec.sort]
    sorts.extend((d.key, False) for d in spec.dimensions if d.key not in {s.key for s in spec.sort})
    for key, desc in reversed(sorts):
        known = [row for row in rows if row[key] is not None]
        known.sort(key=lambda row: row[key], reverse=desc)
        rows = known + [row for row in rows if row[key] is None]
    result = rows[:spec.limit]
    full_totals = {}
    with localcontext() as ctx:
        ctx.prec = 50
        if spec.full_group_totals:
            for m in spec.measures:
                if m.op not in {"count", "sum", "present", "missing"}:
                    continue
                cells = [row[m.key] for row in rows if row[m.key] is not None]
                if m.op in INTEGER_OPS:
                    full_totals[m.key] = sum(cells)
                elif not cells:
                    full_totals[m.key] = None
                else:
                    value = sum((Decimal(v) for v in cells), Decimal(0))
                    value = value.quantize(Decimal(1).scaleb(-m.precision), rounding=ROUND_HALF_UP)
                    if Decimal(str(float(value))) != value:
                        raise ValueError(f"度量 {m.key} 的全量合计超出可精确显示范围，请换算单位")
                    full_totals[m.key] = float(value)
        for row in result:
            for m in spec.measures:
                if not query.preserve_measure_values and m.op not in INTEGER_OPS and row[m.key] is not None:
                    rounded = Decimal(row[m.key]).quantize(Decimal(1).scaleb(-m.precision), rounding=ROUND_HALF_UP)
                    if Decimal(str(float(rounded))) != rounded:
                        raise ValueError(f"度量 {m.key} 超出可精确显示范围，请换算单位")
                    row[m.key] = float(rounded)
    samples = [row.pop("_samples", {}) for row in result]
    return {
        "id": metric_id,
        **({"groupCoverage":{"all":len(rows),"listed":len(result),"omitted":len(rows)-len(result)},
            "fullMeasureTotals":full_totals} if spec.full_group_totals else {}),
        "sampleCounts": {m.key: [s.get(m.key, 0) for s in samples] for m in spec.measures if m.op in {"avg", "sum"} or any(m.key in s for s in samples)},
        "items": result,
        "dataset": spec.dataset,
        "columns": [
            {"key": d.key, "type": "string" if d.grain else query.types[d.field], "nullable": True}
            for d in spec.dimensions
        ] + [
            {"key": m.key, "type": "integer" if m.op in INTEGER_OPS else "number",
             "nullable": m.op not in INTEGER_OPS}
            for m in spec.measures
        ],
        "total": total,
        "groups": len(rows),
        "complete": len(result) == len(rows),
        "approximate": False,
        "engine": engine,
        "version": version,
        "timezone": query.timezone,
        "dimensions": [d.model_dump(exclude_none=True) for d in spec.dimensions],
        "filtered": bool(query.where),
        "order": [s.model_dump() for s in spec.sort],
        "measures": [m.model_dump(exclude_none=True) for m in spec.measures],
        "labels": {x.key: x.label or x.key for x in [*spec.dimensions, *spec.measures]},
        "units": {m.key: m.unit for m in spec.measures},
        "precision": {m.key: m.precision for m in spec.measures},
    }
