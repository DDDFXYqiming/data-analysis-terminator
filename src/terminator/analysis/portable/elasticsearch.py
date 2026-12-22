from __future__ import annotations

import time
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from typing import Any

from terminator.analysis.portable.definition import DATES, bucket_name, decimal_value, offset_minutes
from terminator.analysis.portable.query import MAX_COMPOSITE_KEYS, MAX_GROUPS, Predicate, Query, finish
from .statistics import columns, compute, compute_exact, exact_keys, exact_stream, extended, presence_only
from terminator.data.es_client import IncompleteSearch
from terminator.data.es_snapshot import PointInTime

ES_TYPES = {
    "string": {"keyword"}, "keyword": {"keyword"},
    "number": {"double", "integer", "short", "long", "byte"},
    "float": {"double"}, "integer": {"integer", "short", "long", "byte"},
    "date": {"date"}, "datetime": {"date"}, "boolean": {"boolean"},
}
PAGE_SIZE = 1000
_GOVERNANCE_PAGE_SIZE = 2048
_GOVERNANCE_SECONDS = 300


def _check_mapping(mapping, query: Query) -> None:
    for name in query.fields:
        prop = mapping.get(name)
        if not prop and "." in name:
            parent, key = name.rsplit(".", 1)
            prop = mapping.get(parent, {}).get("fields", {}).get(key)
        if not prop:
            raise ValueError(f"ES 未声明字段「{name}」，请检查数据映射")
        actual_type = prop.get("type")
        declared_type = query.types[name]
        if actual_type not in ES_TYPES.get(declared_type, set()) or prop.get("doc_values") is False:
            if actual_type == "float" and declared_type in {"float", "number"} and prop.get("doc_values") is not False:
                raise ValueError(
                    f"ES 字段「{name}」使用单精度浮点数（float），此统计无法保证与本地同口径，已停止。"
                    "如需跨引擎核对，请保留旧索引，用原始表新建方案并将该列设为「数值」，再核对结果。"
                )
            raise ValueError(f"ES 字段「{name}」的映射不支持此分析，请使用匹配的单值字段或 keyword 子列")
        if any(k in prop for k in ("normalizer", "null_value", "script")):
            raise ValueError(f"ES 字段「{name}」在索引中经过额外转换，无法保证与原始值同口径")


def _filter(query: Query) -> dict:
    def encode(v):
        if isinstance(v, Decimal):
            return float(v)
        if isinstance(v, datetime):
            return v.isoformat(timespec="milliseconds") + "Z"
        return v.isoformat() if isinstance(v, date) else v

    clauses = []
    for p in query.where:
        exists = {"exists": {"field": p.field}}
        values = [encode(v) for v in p.values]
        if p.op == "is_null":
            clauses.append({"bool": {"must_not": [exists]}})
        elif p.op == "not_null":
            clauses.append(exists)
        elif p.op == "in":
            clauses.append({"terms": {p.field: values}})
        elif p.op in {"eq", "ne"}:
            term = {"term": {p.field: values[0]}}
            clauses.append(term if p.op == "eq" else {"bool": {"filter": [exists], "must_not": [term]}})
        else:
            clauses.append({"range": {p.field: {p.op: values[0]}}})
    return {"bool": {"filter": clauses}} if clauses else {"match_all": {}}


def _sources(query: Query, field: str | tuple[str, ...] | None) -> list[dict]:
    sources = []
    for i, dim in enumerate(query.spec.dimensions):
        opts = {"field": dim.field, "missing_bucket": True}
        if dim.grain and dim.grain != "instant":
            zone = "UTC" if query.types[dim.field] == "date" else query.timezone
            src = {"date_histogram": {**opts, "calendar_interval": dim.grain, "time_zone": zone}}
        else:
            src = {"terms": opts}
        sources.append({f"d{i}": src})
    if isinstance(field, tuple):
        for i, name in enumerate(field):
            sources.append({f"f{i}": {"terms": {"field": name, "missing_bucket": True}}})
    elif field is not None:
        sources.append({"value": {"terms": {"field": field, "missing_bucket": True}}})
    return sources


def _dimension_key(query: Query, keys: dict) -> tuple:
    result = []
    for i, dim in enumerate(query.spec.dimensions):
        value = keys[f"d{i}"]
        if value is not None:
            if dim.grain == "instant":
                value = bucket_name(datetime(1970, 1, 1) + timedelta(milliseconds=value), "instant")
            elif dim.grain:
                offset = 0 if query.types[dim.field] == "date" else offset_minutes(query.timezone)
                stamp = datetime.fromtimestamp(value / 1000, timezone.utc) + timedelta(minutes=offset)
                value = bucket_name(stamp, dim.grain)
            elif query.types[dim.field] == "boolean":
                value = bool(value)
        result.append(value)
    return tuple(result)


class ElasticAnalysis:
    def __init__(self, client, index: str, *, snapshot: PointInTime | None = None):
        self.client = client
        self.index = index
        self.snapshot = snapshot if snapshot is not None else PointInTime(client, index)
        self._owns_snapshot = snapshot is None

    def __enter__(self):
        definitions = self.client.indices.get_mapping(index=self.index)
        if len(definitions) != 1:
            raise ValueError("通用分析只支持绑定单个 ES 索引")
        self.fields = next(iter(definitions.values())).get("mappings", {}).get("properties", {})
        if self._owns_snapshot:
            self.snapshot.__enter__()
        return self

    def __exit__(self, *exc):
        if self._owns_snapshot:
            self.snapshot.__exit__(*exc)

    def search(self, body: dict, *, request_timeout=None):
        return self.snapshot.search(body, phase="通用聚合", request_timeout=request_timeout)

    def _search(self, query: Query, aggs: dict):
        body = {
            "size": 0, "timeout": "30s",
            "query": _filter(query), "track_total_hits": True, "aggs": aggs,
        }
        page = self.search(body)
        total = page.get("hits", {}).get("total", {})
        if page.get("terminated_early") or total.get("relation") != "eq" or type(total.get("value")) is not int:
            raise IncompleteSearch("ES 查询提前结束或匹配行数不精确")
        return total["value"], page.get("aggregations", {})

    def _validate(self, query: Query) -> int:
        _check_mapping(self.fields, query)
        tests = {}
        flags = presence_only(query) if extended(query) and len(columns(query)) == 1 else set()
        for i, field in enumerate(sorted(query.fields)):
            tests[f"v{i}"] = {"value_count": {"field": field}}
            tests[f"n{i}"] = {"filter": {"exists": {"field": field}}}
        if query.fields:
            tests["ignored"] = {"filter": {"terms": {"_ignored": sorted(query.fields)}}}
        total, stats = self._search(query, tests)
        for i, field in enumerate(sorted(query.fields)):
            if field not in flags and stats[f"v{i}"]["value"] != stats[f"n{i}"]["doc_count"]:
                raise ValueError(f"ES 字段「{field}」包含多值，不能按单值列聚合")
        if query.fields and stats["ignored"]["doc_count"]:
            raise ValueError("ES 忽略了参与统计的字段值，请核对映射和字段长度")
        return total

    def _buckets(self, query: Query, field: str | tuple[str, ...] | None, total: int, deadline: float,
                 *, page_size=PAGE_SIZE, max_keys=MAX_COMPOSITE_KEYS):
        composite = {"size": page_size, "sources": _sources(query, field)}
        if not composite["sources"]:
            if total:
                yield {}, total
            return
        seen = set()
        previous = set()
        rows = 0
        keys = 0
        while rows < total:
            if time.monotonic() > deadline:
                raise IncompleteSearch("ES 分组分页超时，未返回部分结果")
            count, aggs = self._search(query, {"groups": {"composite": composite}})
            if time.monotonic() > deadline:
                raise IncompleteSearch("ES 分组分页超时，未返回部分结果")
            if count != total:
                raise IncompleteSearch("ES 分页匹配行数变化")
            buckets = aggs["groups"]["buckets"]
            if not buckets:
                raise IncompleteSearch("ES 分桶未覆盖全部匹配记录")
            page = set()
            for bucket in buckets:
                entry = tuple(sorted(bucket["key"].items()))
                if entry in page or entry in previous:
                    raise IncompleteSearch("ES 分桶出现重复项，无法确认统计完整性")
                page.add(entry)
                keys += 1
                if keys > max_keys:
                    raise ValueError(f"精确分析超过 {max_keys} 个组合键，请缩小范围")
                weight = bucket["doc_count"]
                if type(weight) is not int or weight <= 0:
                    raise IncompleteSearch("ES 分桶记录数无效")
                rows += weight
                yield bucket["key"], weight
            previous = page
            after = aggs["groups"].get("after_key")
            if after and tuple(sorted(after.items())) in seen:
                raise IncompleteSearch("ES 分页游标重复")
            if rows == total:
                break
            if not after:
                raise IncompleteSearch("ES 分页中断，缺少下一页游标")
            seen.add(tuple(sorted(after.items())))
            composite["after"] = after
        if rows != total:
            raise IncompleteSearch("ES 分桶记录数与总数不符，请核对是否有多值字段")

    def _observations(self, query: Query, total: int, deadline: float, *, governance=False):
        names = columns(query)
        if len(names) == 1 and presence_only(query):
            for op, value in (("not_null", True), ("is_null", None)):
                scoped = replace(query, where=(*query.where, Predicate(names[0], op, ())))
                size, _ = self._search(scoped, {})
                for keys, count in self._buckets(scoped, None, size, deadline):
                    yield _dimension_key(query, keys), (value,), count
            return
        buckets = (self._buckets(query, names, total, deadline, page_size=_GOVERNANCE_PAGE_SIZE,
                                 max_keys=exact_keys.MAX_OBSERVATIONS) if governance
                   else self._buckets(query, names, total, deadline))
        for keys, count in buckets:
            values = []
            for i, name in enumerate(names):
                value = keys[f"f{i}"]
                if value is not None:
                    if query.types[name] in DATES:
                        value = datetime.fromtimestamp(value / 1000, timezone.utc).replace(tzinfo=None)
                        if query.types[name] == "date":
                            value = value.date()
                    elif query.types[name] == "boolean":
                        value = bool(value)
                    elif query.types[name] in {"number", "float"}:
                        value = decimal_value(value)
                values.append(value)
            yield _dimension_key(query, keys), values, count

    def execute(self, query: Query, mid: str) -> dict[str, Any]:
        from ..metrics.standalone.governance_actions import BreakdownAnalysis

        governance = isinstance(query.spec, BreakdownAnalysis) and exact_stream(query)
        deadline = time.monotonic() + (_GOVERNANCE_SECONDS if governance else 120)
        total = self._validate(query)
        if extended(query):
            if governance:
                if total > exact_keys.MAX_OBSERVATIONS:
                    raise ValueError(f"治理精确分析超过 {exact_keys.MAX_OBSERVATIONS} 条记录，请缩小范围")
                # Keep all conditional families on the same exhaustive PIT
                # pages. Spill exact keys instead of raising the general RAM cap.
                result = compute_exact(query, mid, self._observations(query, total, deadline, governance=True),
                                       "elasticsearch")
                if time.monotonic() > deadline:
                    raise IncompleteSearch("治理精确统计超时，未返回部分结果")
            else:
                result = compute(query, mid, self._observations(query, total, deadline), "elasticsearch")
            if result["total"] != total:
                raise IncompleteSearch("有效与缺失记录未覆盖所有匹配行")
            return result
        fields = list(dict.fromkeys(m.field for m in query.spec.measures if m.field)) or [None]
        dims = [d.key for d in query.spec.dimensions]
        groups = {} if dims else {(): {}}
        with localcontext() as ctx:
            ctx.prec = 50
            for i, field in enumerate(fields):
                measures = [m for m in query.spec.measures if m.field == field or (i == 0 and not m.field)]
                numeric = any(m.op in {"sum", "avg"} for m in measures)
                states = {}
                for keys, count in self._buckets(query, field, total, deadline):
                    key = _dimension_key(query, keys)
                    state = states.setdefault(key, [0, 0, 0, Decimal(0)])
                    if len(states) > MAX_GROUPS:
                        raise ValueError(f"分组超过 {MAX_GROUPS} 组，请缩小范围")
                    state[0] += count
                    value = keys.get("value")
                    if value is not None:
                        state[1] += count
                        state[2] += 1
                        if numeric:
                            state[3] += decimal_value(value) * count
                if not dims and not states:
                    states[()] = [0, 0, 0, Decimal(0)]
                if i and states.keys() != groups.keys():
                    raise IncompleteSearch("ES 各度量的分组范围不一致")
                for key, (count, valid, distinct, amount) in states.items():
                    row = groups.setdefault(key, dict(zip(dims, key, strict=True)))
                    for m in measures:
                        if m.op == "count":
                            row[m.key] = valid if m.field else count
                        elif m.op == "distinct":
                            row[m.key] = distinct
                        else:
                            row.setdefault("_samples", {})[m.key] = valid
                            row[m.key] = (amount if m.op == "sum" else amount / valid) if valid else None
        return finish(query, mid, list(groups.values()), total, "elasticsearch")
