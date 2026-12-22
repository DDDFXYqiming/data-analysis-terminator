from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from decimal import Decimal, localcontext
from itertools import accumulate
from operator import eq, ge, gt, le, lt, ne

from . import exact_keys
from .definition import BASE_OPS, KEY_OPS, LITERAL_WHERE, NUMERIC, PRESENCE_OPS, WEIGHT_OPS, decimal_value, literal
from .query import MAX_COMPOSITE_KEYS, MAX_GROUPS, Query, finish

_EXACT_OPS = KEY_OPS | {"distinct", "count", "present", "missing", "valid_pct"}


def extended(query: Query) -> bool:
    return any(m.op not in BASE_OPS or m.where for m in query.spec.measures)


def exact_stream(query: Query) -> bool:
    ops = {m.op for m in query.spec.measures}
    return extended(query) and bool(ops & (KEY_OPS | {"distinct"})) and ops <= _EXACT_OPS


def columns(query: Query) -> tuple[str, ...]:
    fields = set()
    for m in query.spec.measures:
        fields.update(m.keys or [])
        fields.update(c.field for c in m.where or [])
        fields.update(f for f in (m.field, m.weight) if f)
    return tuple(sorted(fields))


def presence_only(query: Query) -> set[str]:
    result = {m.field for m in query.spec.measures if m.op in PRESENCE_OPS}
    for m in query.spec.measures:
        if m.op not in PRESENCE_OPS:
            result.discard(m.field)
        result.discard(m.weight)
        result.difference_update(m.keys or [])
        result.difference_update(c.field for c in m.where or [])
    return result.difference(c.field for c in [*query.where, *query.spec.dimensions])


def _matcher(query, conditions):
    tests = []
    for c in conditions:
        raw = c.value if isinstance(c.value, list) else [] if c.value is None else [c.value]
        values = tuple(literal(v, query.types[c.field], query.timezone) for v in raw)
        tests.append((c.field, c.op, frozenset(values) if c.op in ("in", "not_in") else values))

    def matches(row):
        for name, op, values in tests:
            value = row[name]
            if op in ("is_null", "not_null"):
                ok = (value is None) == (op == "is_null")
            elif value is None:
                ok = False
            elif op in ("in", "not_in"):
                ok = (value in values) == (op == "in")
            elif op in LITERAL_WHERE:
                ok = (values[0] in value) == (op == "contains")
            else:
                ok = {"eq": eq, "ne": ne, "lt": lt, "gt": gt, "lte": le, "gte": ge}[op](value, values[0])
            if not ok:
                return False
        return True

    return matches


def _quantiles(counts, measures, valid):
    ordered = sorted(counts)
    ends = list(accumulate(counts[x] for x in ordered))
    for m in measures:
        if m.op == "percentile" and valid:
            pos = Decimal(str(m.percentile)) * (valid - 1) / 100
            index = int(pos)
            a = ordered[bisect_right(ends, index)]
            b = ordered[bisect_right(ends, min(index + 1, valid - 1))]
            yield m.key, a + (pos - index) * (b - a)


def _summarize(counts, matched, measures):
    valid = sum(counts.values())
    ops = {m.op for m in measures}
    values = {"count": valid, "distinct": len(counts), "present": valid, "missing": matched - valid,
              "valid_pct": Decimal(100 * valid) / matched if matched else None}
    if ops & KEY_OPS:
        groups = sum(v > 1 for v in counts.values())
        extra = valid - len(counts)
        values.update(key_count=valid, key_missing=matched - valid, key_distinct=len(counts),
                      duplicate_groups=groups, extra_rows=extra, duplicate_rows=extra + groups,
                      extra_pct=Decimal(100 * extra) / valid if valid else None,
                      duplicate_pct=Decimal(100 * (extra + groups)) / valid if valid else None)
    elif ops & WEIGHT_OPS:
        weight = sum(w * n for (_, w), n in counts.items())
        amount = sum(v * w * n for (v, w), n in counts.items())
        values.update(weighted_sum=amount, weight_total=weight, pair_missing=matched - valid,
                      weighted_avg=amount / weight if weight else None)
    elif valid and ops - PRESENCE_OPS - {"count", "distinct"}:
        total = sum(x * n for x, n in counts.items())
        avg = total / valid
        values.update(sum=total, avg=avg, min=min(counts), max=max(counts))
        if ops & {"var_pop", "var_samp", "stddev_pop", "stddev_samp"}:
            squares = sum((x - avg) ** 2 * n for x, n in counts.items())
            for kind, denom in (("pop", valid), ("samp", valid - 1)):
                if denom:
                    variance = squares / denom
                    values["var_" + kind] = variance
                    values["stddev_" + kind] = variance.sqrt()
    percentiles = dict(_quantiles(counts, measures, valid)) if "percentile" in ops else {}
    return {m.key: percentiles.get(m.key, values.get(m.op)) for m in measures}, valid


def _families(query):
    plans = {}
    for m in query.spec.measures:
        signature = (m.field, tuple(m.keys or []), m.weight, tuple(c.model_dump_json() for c in m.where or []))
        plans.setdefault(signature, []).append(m)
    return [(items, _matcher(query, items[0].where or [])) for items in plans.values()]


def compute_exact(query: Query, mid, source, engine, version=None, *, scratch=None):
    """Spill full typed distinct keys, not approximate counts or clipped rows."""
    dims = [d.key for d in query.spec.dimensions]
    families = _families(query)
    distinct_family = [any(m.op in KEY_OPS or m.op == "distinct" for m in measures) for measures, _ in families]
    names = columns(query)
    groups = {} if dims else {(): 0}
    counts = {} if dims else {0: [[0, 0] for _ in families]}
    total = payload_bytes = label_bytes = 0

    def records():
        nonlocal total, payload_bytes, label_bytes
        for i, (group, fields, weight) in enumerate(source, 1):
            if i > exact_keys.MAX_OBSERVATIONS:
                raise ValueError("精确计数行数超限，未返回部分结果")
            payload_bytes += sum(len(v.encode("utf-8")) for v in fields if isinstance(v, str))
            if payload_bytes > exact_keys.MAX_UTF8_BYTES:
                raise ValueError("精确计数读取字节超限，未返回部分结果")
            if group not in groups:
                if len(groups) >= MAX_GROUPS:
                    raise ValueError("分组超限，计算未完成，请缩小范围")
                label_bytes += len(exact_keys.packed(group))
                if label_bytes > exact_keys.MAX_GROUP_LABEL_BYTES:
                    raise ValueError("精确计数分组标签过大，未返回部分结果")
                groups[group] = len(groups)
                counts[groups[group]] = [[0, 0] for _ in families]
            identifier = groups[group]
            total += weight
            row = dict(zip(names, fields, strict=True))
            for j, (measures, matches) in enumerate(families):
                if not matches(row):
                    continue
                count = counts[identifier][j]
                count[0] += weight
                m = measures[0]
                if m.keys:
                    value = tuple(row[k] for k in m.keys)
                    if any(v is None or isinstance(v, str) and not v.strip() for v in value):
                        continue
                else:
                    value = row[m.field] if m.field else 1
                    if value is None:
                        continue
                if distinct_family[j]:
                    yield identifier, j, exact_keys.packed(value), weight
                else:
                    count[1] += weight

    with exact_keys.ExactKeys(root=scratch) as store:
        store.add(records())
        rolled = {(group, family): (unique, valid, dup)
                  for group, family, unique, valid, dup in store.totals()}
    rows = []
    with localcontext() as ctx:
        ctx.prec = 90
        for group, identifier in groups.items():
            row = dict(zip(dims, group, strict=True))
            samples, hits = {}, {}
            for j, (measures, _) in enumerate(families):
                matched, valid = counts[identifier][j]
                unique, dup = 0, 0
                if distinct_family[j]:
                    unique, valid, dup = rolled.get((identifier, j), (0, 0, 0))
                extra = valid - unique
                values = {
                    "count": valid, "distinct": unique, "present": valid, "missing": matched - valid,
                    "valid_pct": Decimal(100 * valid) / matched if matched else None,
                    "key_count": valid, "key_missing": matched - valid, "key_distinct": unique,
                    "duplicate_groups": dup, "extra_rows": extra, "duplicate_rows": extra + dup,
                    "extra_pct": Decimal(100 * extra) / valid if valid else None,
                    "duplicate_pct": Decimal(100 * (extra + dup)) / valid if valid else None,
                }
                for m in measures:
                    row[m.key] = values[m.op]
                    samples[m.key], hits[m.key] = valid, matched
            rows.append({**row, "_samples": samples, "_matched": hits})
    return _publish(query, mid, rows, total, engine, version, dims)


def compute(query: Query, mid, source, engine, version=None):
    dims = [d.key for d in query.spec.dimensions]
    families = _families(query)
    def initial():
        return [[Counter(), 0] for _ in families]

    states = {} if dims else {(): initial()}
    total = 0
    names = columns(query)
    for i, (group, fields, count) in enumerate(source, 1):
        if i > MAX_COMPOSITE_KEYS:
            raise ValueError("统计组合键超限，计算未完成，请缩小范围")
        if group not in states:
            if len(states) >= MAX_GROUPS:
                raise ValueError("分组超限，计算未完成，请缩小范围")
            states[group] = initial()
        total += count
        row = dict(zip(names, fields, strict=True))
        for j, (measures, matches) in enumerate(families):
            if not matches(row):
                continue
            state = states[group][j]
            state[1] += count
            m = measures[0]
            if m.keys:
                key = tuple(row[k] for k in m.keys)
                if any(v is None or isinstance(v, str) and not v.strip() for v in key):
                    continue
            else:
                key = row[m.field] if m.field else 1
                if m.weight and row[m.weight] is not None and row[m.weight] < 0:
                    raise ValueError(f"权重字段「{m.weight}」存在负值，请修正后再计算")
                if key is None or (m.weight and row[m.weight] is None):
                    continue
                if m.field and query.types[m.field] in NUMERIC and not isinstance(key, bool):
                    key = decimal_value(key)
                if m.weight:
                    key = (key, decimal_value(row[m.weight]))
            state[0][key] += count
    rows = []
    with localcontext() as ctx:
        ctx.prec = 90
        for group, parts in states.items():
            row = dict(zip(dims, group, strict=True))
            samples, hits = {}, {}
            for (measures, _), (counts, matched) in zip(families, parts, strict=True):
                values, valid = _summarize(counts, matched, measures)
                row.update(values)
                for m in measures:
                    samples[m.key], hits[m.key] = valid, matched
            row["_samples"] = samples
            row["_matched"] = hits
            rows.append(row)
    return _publish(query, mid, rows, total, engine, version, dims)


def _publish(query, mid, rows, total, engine, version, dims):
    result = finish(query, mid, rows, total, engine, version)
    hits = [row.pop("_matched") for row in result["items"]]
    result["matchedCounts"] = {m.key: [h[m.key] for h in hits] for m in query.spec.measures}
    if not dims:
        result["values"] = result["items"][0].copy()
    return result
